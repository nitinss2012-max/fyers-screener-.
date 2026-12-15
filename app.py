import json
import os
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone, time as dt_time
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urlparse
import pandas as pd
import requests
import streamlit as st
from fyers_apiv3 import fyersModel

st.set_page_config(page_title="Bharat Market", page_icon="📊", layout="wide")
st.subheader("📊 Bharat Market")

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
DEFAULT_REDIRECT_URI = "https://trade.fyers.in/api-login/redirect-uri/index.html"

BULLISH_WORDS = [
    "order", "wins", "won", "bagged", "profit", "surge", "jump", "approval", "approved",
    "usfda", "dividend", "bonus", "buyback", "upgrade", "target raised", "outperform",
    "buy rating", "partnership", "contract", "acquisition", "acquire", "expansion", "strong",
    "record", "growth", "rises", "gains", "stake buy", "relief", "clearance"
]

BEARISH_WORDS = [
    "loss", "fall", "falls", "drop", "plunge", "penalty", "fine", "raid", "sebi", "notice",
    "downgrade", "cut", "sell rating", "fraud", "default", "resign", "resignation",
    "probe", "investigation", "recall", "warning", "weak", "slump", "decline", "fire",
    "ban", "suspend", "dispute", "tax demand", "show cause"
]

BLOCKED_SOURCES = ["upstox", "groww", "angelone", "5paisa", "zerodha", "icicidirect", "hdfcsec"]


def load_store():
    data = {
        "client_id": st.secrets.get("FYERS_CLIENT_ID", "") if "FYERS_CLIENT_ID" in st.secrets else "",
        "secret_key": st.secrets.get("FYERS_SECRET_KEY", "") if "FYERS_SECRET_KEY" in st.secrets else "",
        "redirect_uri": st.secrets.get("FYERS_REDIRECT_URI", DEFAULT_REDIRECT_URI) if "FYERS_REDIRECT_URI" in st.secrets else DEFAULT_REDIRECT_URI,
        "access_token": "",
        "token_date": ""
    }
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                for k in ["client_id", "secret_key", "redirect_uri", "access_token", "token_date"]:
                    if saved.get(k):
                        data[k] = saved[k]
        except Exception:
            pass
    return data


def save_store(client_id, secret_key, redirect_uri, access_token, token_date):
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "client_id": client_id.strip(),
            "secret_key": secret_key.strip(),
            "redirect_uri": redirect_uri.strip(),
            "access_token": access_token.strip(),
            "token_date": token_date
        }, f)


def extract_auth_code(raw_input):
    text = raw_input.strip()
    if "auth_code=" in text:
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
        if "auth_code" in qs and qs["auth_code"]:
            return qs["auth_code"][0].strip()
        part = text.split("auth_code=", 1)[1]
        return part.split("&", 1)[0].strip()
    return text


def classify_headline_sentiment(headline):
    low = headline.lower()
    b_score = sum(1 for w in BULLISH_WORDS if w in low)
    s_score = sum(1 for w in BEARISH_WORDS if w in low)
    if b_score > s_score:
        return "🟢 Bullish", b_score - s_score
    elif s_score > b_score:
        return "🔴 Bearish", s_score - b_score
    return "⚪ Neutral", 0


def build_readable_link(clean_title, source_name, rss_link):
    search_q = urllib.parse.quote(f"{clean_title} {source_name}")
    english_article_url = f"https://www.google.com/search?q={search_q}&tbm=nws"
    if rss_link and "news.google.com" not in rss_link:
        english_article_url = rss_link
    return english_article_url


@st.cache_data(ttl=1800)
def fetch_stock_news(symbol_name, days_window=7):
    try:
        query = urllib.parse.quote(f"{symbol_name} stock market news when:{days_window}d -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            items = root.findall(".//item")[:10]
            now_ist = datetime.now(IST)
            cutoff_dt = now_ist - timedelta(days=days_window)

            news_list = []
            for item in items:
                raw_title = item.find("title").text if item.find("title") is not None else ""
                rss_link = item.find("link").text if item.find("link") is not None else ""
                pub_raw = item.find("pubDate").text if item.find("pubDate") is not None else ""
                source_el = item.find("source")
                source_name = source_el.text.strip() if (source_el is not None and source_el.text) else ""

                if not raw_title:
                    continue

                combined_check = f"{raw_title} {source_name} {rss_link}".lower()
                if any(b in combined_check for b in BLOCKED_SOURCES):
                    continue

                pub_ist_str = pub_raw
                if pub_raw:
                    try:
                        dt_pub = parsedate_to_datetime(pub_raw).astimezone(IST)
                        if dt_pub < cutoff_dt:
                            continue
                        pub_ist_str = dt_pub.strftime("%a, %d-%b %I:%M %p")
                    except Exception:
                        pass

                sentiment_label, _ = classify_headline_sentiment(raw_title)
                eng_link = build_readable_link(raw_title, source_name, rss_link)

                news_list.append({
                    "title": raw_title,
                    "source": source_name,
                    "link": rss_link,
                    "published": pub_ist_str,
                    "sentiment": sentiment_label,
                    "eng_link": eng_link,
                    "check": combined_check,
                })
            return news_list
        return []
    except Exception:
        return []


def load_stock_universe(csv_path: str = "nifty500_stocks.csv") -> list:
    rows = []
    seen = set()
    universe = []

    if csv_path and os.path.exists(csv_path):
        try:
            df_list = pd.read_csv(csv_path)
            cols_lower = {str(c).strip().lower(): c for c in df_list.columns}
            sym_col = cols_lower.get("symbol") or df_list.columns[0]
            sec_col = cols_lower.get("sector") or cols_lower.get("industry")

            for _, r in df_list.iterrows():
                raw_sym = str(r.get(sym_col, "")).strip()
                if not raw_sym or raw_sym.lower() == "nan":
                    continue
                sector_val = str(r.get(sec_col, "Nifty 500")).strip() if sec_col else "Nifty 500"
                if not sector_val or sector_val.lower() == "nan":
                    sector_val = "Nifty 500"
                rows.append((raw_sym, sector_val))
        except Exception:
            rows = []

    if not rows:
        rows = [
            ("RELIANCE", "Oil & Gas"),
            ("TCS", "IT"),
            ("SBIN", "Financial Services"),
        ]

    for raw_sym, sector in rows:
        sym_clean = str(raw_sym).strip()
        if not sym_clean:
            continue
        if sym_clean.startswith("NSE:") and sym_clean.endswith("-EQ"):
            fyers_sym = sym_clean
        elif sym_clean.startswith("NSE:"):
            fyers_sym = f"{sym_clean}-EQ"
        elif sym_clean.endswith("-EQ"):
            fyers_sym = f"NSE:{sym_clean}"
        else:
            fyers_sym = f"NSE:{sym_clean}-EQ"

        if fyers_sym in seen:
            continue
        seen.add(fyers_sym)
        short_name = fyers_sym.replace("NSE:", "").replace("-EQ", "")
        universe.append((fyers_sym, short_name, sector))

    return universe


def get_candles(fyers, symbol, resolution, days_back):
    end_date = datetime.now(IST)
    start_date = end_date - timedelta(days=days_back)
    data = {
        "symbol": symbol,
        "resolution": resolution,
        "date_format": "1",
        "range_from": start_date.strftime("%Y-%m-%d"),
        "range_to": end_date.strftime("%Y-%m-%d"),
        "cont_flag": "1"
    }
    res = fyers.history(data=data)
    if res.get("s") == "ok" and "candles" in res and len(res["candles"]) > 0:
        df = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
        return df
    return pd.DataFrame()


def fetch_fyers_history_df(fyers, symbol, resolution="D", days_back=280):
    return get_candles(fyers, symbol, resolution, days_back)


def compute_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50.0)


def fetch_index_oi_sr(fyers, index_symbol, strike_count=12):
    """Fetch Option Chain from Fyers and calculate Support & Resistance via Change in OI."""
    try:
        res = fyers.optionchain(data={"symbol": index_symbol, "strikecount": strike_count, "timestamp": ""})
        if res.get("s") != "ok" or "data" not in res:
            return None, f"API Error: {res.get('message', res)}"

        oc_data = res["data"]
        options_chain = oc_data.get("optionsChain", [])
        if not options_chain:
            return None, "Option chain data उपलब्ध नाही."

        spot_ltp = None
        strikes_map = {}

        for row in options_chain:
            opt_type = str(row.get("option_type", "")).upper()
            strike = row.get("strike_price")
            if opt_type == "" or strike in (-1, 0, None):
                if row.get("ltp"):
                    spot_ltp = float(row["ltp"])
                continue

            strike = float(strike)
            if strike not in strikes_map:
                strikes_map[strike] = {
                    "Strike": strike,
                    "CE_OI": 0,
                    "CE_Chg_OI": 0,
                    "CE_LTP": 0.0,
                    "PE_OI": 0,
                    "PE_Chg_OI": 0,
                    "PE_LTP": 0.0,
                }

            oi_val = int(row.get("oi", 0) or 0)
            oich_val = int(row.get("oich", 0) or 0)
            ltp_val = float(row.get("ltp", 0.0) or 0.0)

            if opt_type == "CE":
                strikes_map[strike]["CE_OI"] = oi_val
                strikes_map[strike]["CE_Chg_OI"] = oich_val
                strikes_map[strike]["CE_LTP"] = ltp_val
            elif opt_type == "PE":
                strikes_map[strike]["PE_OI"] = oi_val
                strikes_map[strike]["PE_Chg_OI"] = oich_val
                strikes_map[strike]["PE_LTP"] = ltp_val

        if not strikes_map:
            return None, "Strike data रिकामा आहे."

        df_oc = pd.DataFrame(sorted(strikes_map.values(), key=lambda x: x["Strike"]))
        if spot_ltp is None:
            spot_ltp = float(df_oc["Strike"].median())

        ce_pos = df_oc[df_oc["CE_Chg_OI"] > 0]
        if not ce_pos.empty:
            res_row = ce_pos.loc[ce_pos["CE_Chg_OI"].idxmax()]
            res2_df = ce_pos.sort_values("CE_Chg_OI", ascending=False)
            res2_strike = res2_df.iloc[1]["Strike"] if len(res2_df) > 1 else res_row["Strike"]
        else:
            res_row = df_oc.loc[df_oc["CE_OI"].idxmax()]
            res2_strike = res_row["Strike"]

        pe_pos = df_oc[df_oc["PE_Chg_OI"] > 0]
        if not pe_pos.empty:
            sup_row = pe_pos.loc[pe_pos["PE_Chg_OI"].idxmax()]
            sup2_df = pe_pos.sort_values("PE_Chg_OI", ascending=False)
            sup2_strike = sup2_df.iloc[1]["Strike"] if len(sup2_df) > 1 else sup_row["Strike"]
        else:
            sup_row = df_oc.loc[df_oc["PE_OI"].idxmax()]
            sup2_strike = sup_row["Strike"]

        total_ce_chg = int(df_oc["CE_Chg_OI"].sum())
        total_pe_chg = int(df_oc["PE_Chg_OI"].sum())
        pcr_chg = round(total_pe_chg / total_ce_chg, 2) if total_ce_chg != 0 else 0.0

        if total_pe_chg > total_ce_chg * 1.15:
            oi_trend = "🟢 Bullish (Put Writing जास्त)"
        elif total_ce_chg > total_pe_chg * 1.15:
            oi_trend = "🔴 Bearish (Call Writing जास्त)"
        else:
            oi_trend = "🟡 Sideways / Range-Bound"

        summary = {
            "spot": round(spot_ltp, 2),
            "resistance_1": res_row["Strike"],
            "res1_chg_oi": int(res_row["CE_Chg_OI"]),
            "resistance_2": res2_strike,
            "support_1": sup_row["Strike"],
            "sup1_chg_oi": int(sup_row["PE_Chg_OI"]),
            "support_2": sup2_strike,
            "total_ce_chg": total_ce_chg,
            "total_pe_chg": total_pe_chg,
            "pcr_chg": pcr_chg,
            "trend": oi_trend,
            "df_oc": df_oc,
        }
        return summary, None
    except Exception as e:
        return None, str(e)


def evaluate_nifty500_stock(
    symbol,
    df,
    min_price=50.0,
    max_price=50000.0,
    min_vol_ratio=1.0,
    min_turnover=5_00_00_000,
    support_tol=0.02,
):
    if df is None or df.empty or len(df) < 55:
        return None

    df = df.copy()
    df["EMA_10"] = df["close"].ewm(span=10, adjust=False).mean()
    df["EMA_30"] = df["close"].ewm(span=30, adjust=False).mean()
    df["EMA_50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["EMA_200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["VOL_SMA_20"] = df["volume"].rolling(20).mean()
    df["RSI_14"] = compute_rsi(df["close"], 14)

    c_prev2 = df.iloc[-3]
    c_yest = df.iloc[-2]
    c_today = df.iloc[-1]

    close_today = float(c_today["close"])
    vol_today = float(c_today["volume"])
    turnover = close_today * vol_today

    if not (min_price <= close_today <= max_price):
        return None
    if turnover < min_turnover:
        return None

    y_low = float(c_yest["low"])
    y_close = float(c_yest["close"])
    y_open = float(c_yest["open"])
    y_high = float(c_yest["high"])
    ema50_y = float(c_yest["EMA_50"])
    ema200_y = float(c_yest["EMA_200"])

    near_50 = abs(y_low - ema50_y) / ema50_y <= support_tol and y_close >= ema50_y * (1 - support_tol * 0.5)
    near_200 = (len(df) >= 150) and (abs(y_low - ema200_y) / ema200_y <= support_tol) and (y_close >= ema200_y * (1 - support_tol * 0.5))

    if not (near_50 or near_200):
        return None
    support_used = "200 EMA" if near_200 else "50 EMA"

    if not (y_close > y_open):
        return None

    y_range = y_high - y_low
    if y_range <= 0:
        return None
    y_body = y_close - y_open
    y_lower_wick = y_open - y_low
    y_upper_wick = y_high - y_close

    is_hammer = (y_lower_wick >= y_body * 1.8) and (y_upper_wick <= y_body * 0.5)
    is_engulfing = (
        (float(c_prev2["close"]) < float(c_prev2["open"]))
        and (y_open <= float(c_prev2["close"]))
        and (y_close >= float(c_prev2["open"]))
    )

    if not (is_hammer or is_engulfing):
        return None
    pattern_matched = "Bullish Engulfing" if is_engulfing else "Hammer"

    if not (close_today > y_high):
        return None

    vol_sma20 = float(c_today["VOL_SMA_20"]) if pd.notna(c_today["VOL_SMA_20"]) else 0.0
    if vol_sma20 <= 0 or vol_today <= vol_sma20:
        return None
    vol_ratio = round(vol_today / vol_sma20, 2)
    if vol_ratio < min_vol_ratio:
        return None

    rsi_yest = float(c_yest["RSI_14"])
    rsi_today = float(c_today["RSI_14"])
    ema10_today = float(c_today["EMA_10"])
    ema30_today = float(c_today["EMA_30"])

    if not (30.0 <= rsi_yest <= 48.0):
        return None
    if not (rsi_today > rsi_yest):
        return None
    if not (ema10_today > ema30_today):
        return None

    short_sym = symbol.replace("NSE:", "").replace("-EQ", "")
    news_items = fetch_stock_news(short_sym, days_window=7)
    news_sentiment = news_items[0]["sentiment"] if news_items else "⚪ Neutral"

    return {
        "Close": round(close_today, 2),
        "Prev_High": round(y_high, 2),
        "Support_EMA": support_used,
        "Yest_Pattern": pattern_matched,
        "RSI_Yest_to_Now": f"{round(rsi_yest, 1)} → {round(rsi_today, 1)}",
        "Vol_Spike_x": vol_ratio,
        "Turnover_Cr": round(turnover / 1_00_00_000, 2),
        "News Sentiment": news_sentiment,
        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_sym)}",
    }


def detect_daily_candlestick(df_daily, min_vol_mult=1.2):
    if len(df_daily) < 22:
        return None, None, 0.0

    c0 = df_daily.iloc[-2]
    c1 = df_daily.iloc[-1]
    avg_vol_20 = df_daily["volume"].iloc[-21:-1].mean()
    rel_vol = round(c1["volume"] / avg_vol_20, 2) if avg_vol_20 > 0 else 0.0

    if rel_vol < min_vol_mult:
        return None, None, rel_vol

    o0, h0, l0, cl0 = c0["open"], c0["high"], c0["low"], c0["close"]
    o1, h1, l1, cl1 = c1["open"], c1["high"], c1["low"], c1["close"]

    total_range = h1 - l1
    if total_range <= 0:
        return None, None, rel_vol

    body = abs(cl1 - o1)
    upper_wick = h1 - max(o1, cl1)
    lower_wick = min(o1, cl1) - l1
    body_ratio = body / total_range

    prev_10_high = df_daily["high"].iloc[-11:-1].max()
    prev_10_low = df_daily["low"].iloc[-11:-1].min()

    if (cl0 < o0) and (cl1 > o1) and (o1 <= cl0) and (cl1 >= o0) and (body_ratio >= 0.55):
        return "Bullish", "Bullish Engulfing", rel_vol
    if (lower_wick >= body * 2.0) and (upper_wick <= body * 0.4) and (cl1 >= o1):
        return "Bullish", "Hammer", rel_vol
    if (cl1 > o1) and (body_ratio >= 0.72) and (cl1 > prev_10_high or cl1 > h0):
        return "Bullish", "Strong Bullish Breakout", rel_vol

    if (cl0 > o0) and (cl1 < o1) and (o1 >= cl0) and (cl1 <= o0) and (body_ratio >= 0.55):
        return "Bearish", "Bearish Engulfing", rel_vol
    if (upper_wick >= body * 2.0) and (lower_wick <= body * 0.4) and (cl1 <= o1):
        return "Bearish", "Shooting Star", rel_vol
    if (cl1 < o1) and (body_ratio >= 0.72) and (cl1 < prev_10_low or cl1 < l0):
        return "Bearish", "Strong Bearish Breakdown", rel_vol

    return None, None, rel_vol


def detect_early_breakout_5m(
    df_5m,
    df_daily=None,
    vol_mult_early=1.8,
    min_early_move_pct=0.8,
    max_move_pct=3.5,
    near_level_pct=0.35,
):
    """
    9:20 ते 9:45 AM प्री-ब्रेकआउट / अर्ली मोमेंटम स्कॅनर:
    मोठी रॅली पूर्ण होण्यापूर्वीच (Early Stage मध्ये) खालील अटींवर स्टॉक पकडतो:
    1. Opening Range (9:15-9:20 किंवा 9:15-9:30) हाय/लो ब्रेकआउट किंवा त्या जवळ (Near Breakout)
    2. सुरुवातीच्या 5m कॅन्डल्समध्ये जोरदार व्हॉल्यूम उडी (Volume Spike vs मागील दिवसांच्या 5m सरासरीच्या)
    3. कालच्या High/Low च्या जवळ किंवा ताजा ब्रेकआउट, आणि अद्याप रॅली अति-वाढलेली नाही (<= max_move_pct)
    4. मजबूत कॅन्डल क्लोज (Bullish: Close वरच्या ३०% भागात; Bearish: Close खालच्या ३०% भागात)
    """
    if df_5m is None or df_5m.empty or len(df_5m) < 20:
        return None

    last_date = df_5m["datetime"].dt.date.iloc[-1]
    day_df = df_5m[df_5m["datetime"].dt.date == last_date].reset_index(drop=True)
    prev_df = df_5m[df_5m["datetime"].dt.date < last_date]

    if len(day_df) < 2:
        return None

    # मागील दिवसांच्या सुरुवातीच्या 5m कॅन्डल्सची सरासरी व्हॉल्यूम (09:15 ते 09:45 दरम्यानची)
    if not prev_df.empty:
        prev_morning = prev_df[prev_df["datetime"].dt.strftime("%H:%M") <= "09:45"]
        baseline_vol = float(prev_morning["volume"].mean()) if not prev_morning.empty else float(prev_df["volume"].tail(30).mean())
    else:
        baseline_vol = float(day_df["volume"].iloc[:-1].mean())

    # कालचा Close, High, Low
    prev_close = float(day_df["open"].iloc[0])
    prev_day_high = None
    prev_day_low = None
    if df_daily is not None and not df_daily.empty:
        prev_d = df_daily[df_daily["datetime"].dt.date < last_date]
        if not prev_d.empty:
            prev_close = float(prev_d["close"].iloc[-1])
            prev_day_high = float(prev_d["high"].iloc[-1])
            prev_day_low = float(prev_d["low"].iloc[-1])
        elif len(df_daily) >= 2:
            prev_close = float(df_daily["close"].iloc[-2])
            prev_day_high = float(df_daily["high"].iloc[-2])
            prev_day_low = float(df_daily["low"].iloc[-2])

    # 9:15 ते 9:45 दरम्यानच्या कॅन्डल्स तपासा (सध्या मार्केट चालू असल्यास शेवटची 5m कॅन्डल)
    morning_df = day_df[day_df["datetime"].dt.strftime("%H:%M") <= "09:45"].reset_index(drop=True)
    scan_df = morning_df if len(morning_df) >= 2 else day_df

    first_5m = scan_df.iloc[0]  # 09:15 ची पहिली 5m कॅन्डल
    or_high = float(first_5m["high"])
    or_low = float(first_5m["low"])

    cur = scan_df.iloc[-1]
    c_open = float(cur["open"])
    c_high = float(cur["high"])
    c_low = float(cur["low"])
    c_close = float(cur["close"])
    c_vol = float(cur["volume"])

    c_range = c_high - c_low
    if c_range <= 0:
        return None

    vol_ratio = round(c_vol / baseline_vol, 2) if baseline_vol > 0 else 0.0
    day_chg_pct = ((c_close - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

    # रॅली आधीच खूप निघून गेली असेल तर टाळा (जेणेकरून मोठी मूव्ह होण्याआधीचे स्टॉक्स दिसतील)
    if abs(day_chg_pct) > max_move_pct:
        return None

    # कॅन्डल क्लोज स्ट्रेंथ (Close Position in Candle: 0 = Low, 1 = High)
    close_pos = (c_close - c_low) / c_range

    # Bullish Early Setup तपासणी
    or_bull_break = (c_close > or_high) and (c_close > c_open)
    near_or_high = (not or_bull_break) and (0 <= (or_high - c_close) / or_high * 100.0 <= near_level_pct) and (c_close > c_open)
    pdh_break_or_near = False
    if prev_day_high and prev_day_high > 0:
        dist_pdh = ((prev_day_high - c_close) / prev_day_high) * 100.0
        pdh_break_or_near = (-0.8 <= dist_pdh <= near_level_pct) and (c_close > c_open)

    # Bearish Early Setup तपासणी
    or_bear_break = (c_close < or_low) and (c_close < c_open)
    near_or_low = (not or_bear_break) and (0 <= (c_close - or_low) / or_low * 100.0 <= near_level_pct) and (c_close < c_open)
    pdl_break_or_near = False
    if prev_day_low and prev_day_low > 0:
        dist_pdl = ((c_close - prev_day_low) / prev_day_low) * 100.0
        pdl_break_or_near = (-0.8 <= dist_pdl <= near_level_pct) and (c_close < c_open)

    vol_spike_ok = vol_ratio >= vol_mult_early

    # Bullish Early Trigger
    if vol_spike_ok and close_pos >= 0.65 and day_chg_pct >= min_early_move_pct and (or_bull_break or near_or_high or pdh_break_or_near):
        tags = [f"5m Vol {vol_ratio}x"]
        if or_bull_break:
            tags.append("9:15 ORB High Break")
        elif near_or_high:
            tags.append("Near 9:15 High")
        if pdh_break_or_near:
            tags.append("Prev Day High Zone")
        return {
            "Signal": "🟢 Early Bullish",
            "Time": cur["datetime"].strftime("%H:%M"),
            "LTP": round(c_close, 2),
            "Move_%": round(day_chg_pct, 2),
            "5m_Vol_x": vol_ratio,
            "Setup_Reason": " | ".join(tags),
        }

    # Bearish Early Trigger
    if vol_spike_ok and close_pos <= 0.35 and day_chg_pct <= -min_early_move_pct and (or_bear_break or near_or_low or pdl_break_or_near):
        tags = [f"5m Vol {vol_ratio}x"]
        if or_bear_break:
            tags.append("9:15 ORB Low Break")
        elif near_or_low:
            tags.append("Near 9:15 Low")
        if pdl_break_or_near:
            tags.append("Prev Day Low Zone")
        return {
            "Signal": "🔴 Early Bearish",
            "Time": cur["datetime"].strftime("%H:%M"),
            "LTP": round(c_close, 2),
            "Move_%": round(day_chg_pct, 2),
            "5m_Vol_x": vol_ratio,
            "Setup_Reason": " | ".join(tags),
        }

    return None


def check_first_15m_to_next_5m(df_15m, df_5m, bias=None, any_time_breakout=True):
    if df_15m.empty or df_5m.empty:
        return False, None, None

    last_day = df_15m["datetime"].dt.date.iloc[-1]
    d15_day = df_15m[df_15m["datetime"].dt.date == last_day]
    d5_day = df_5m[df_5m["datetime"].dt.date == last_day]

    if d15_day.empty or d5_day.empty:
        return False, None, None

    c15 = d15_day.iloc[0]
    after_930 = d5_day[d5_day["datetime"].dt.strftime("%H:%M") >= "09:30"]
    if after_930.empty:
        return False, None, None

    candidates = after_930 if any_time_breakout else after_930.iloc[:1]

    for _, c5 in candidates.iterrows():
        t_str = c5["datetime"].strftime("%H:%M")
        bull_ok = (c5["close"] > c15["high"]) and (c5["close"] > c5["open"])
        bear_ok = (c5["close"] < c15["low"]) and (c5["close"] < c5["open"])

        if bias == "Bullish" and bull_ok:
            info = f"{last_day.strftime('%d-%m')} | 15m H: {round(c15['high'], 2)} -> 5m({t_str}) Cl: {round(c5['close'], 2)}"
            return True, "Bullish", info
        elif bias == "Bearish" and bear_ok:
            info = f"{last_day.strftime('%d-%m')} | 15m L: {round(c15['low'], 2)} -> 5m({t_str}) Cl: {round(c5['close'], 2)}"
            return True, "Bearish", info
        elif bias is None:
            if bull_ok:
                info = f"{last_day.strftime('%d-%m')} | 15m H: {round(c15['high'], 2)} -> 5m({t_str}) Cl: {round(c5['close'], 2)}"
                return True, "Bullish", info
            if bear_ok:
                info = f"{last_day.strftime('%d-%m')} | 15m L: {round(c15['low'], 2)} -> 5m({t_str}) Cl: {round(c5['close'], 2)}"
                return True, "Bearish", info

    return False, None, None


def check_5min_confirmation(df_5m, bias, full_day=True, vol_mult_5m=1.2, require_follow=False):
    if len(df_5m) < 15 or bias not in ("Bullish", "Bearish"):
        return False, None

    last_idx = len(df_5m) - 2 if require_follow else len(df_5m) - 1
    if not full_day:
        indices = [last_idx]
    else:
        last_date = df_5m["datetime"].dt.date.iloc[-1]
        today_mask = df_5m["datetime"].dt.date == last_date
        day_indices = df_5m.index[today_mask].tolist()
        indices = [i for i in day_indices if 10 <= i <= last_idx]

    for i in reversed(indices):
        window = df_5m.iloc[i - 10:i]
        avg_5m_vol = window["volume"].mean()
        c_trig = df_5m.iloc[i]
        c_follow = df_5m.iloc[i + 1] if (i + 1 < len(df_5m)) else c_trig

        if bias == "Bullish":
            res_level = window["high"].max()
            b1 = c_trig["close"] > res_level and c_trig["close"] > c_trig["open"]
            b2 = avg_5m_vol == 0 or c_trig["volume"] >= avg_5m_vol * vol_mult_5m
            b3 = (not require_follow) or (c_follow["close"] >= c_trig["close"])
            if b1 and b2 and b3:
                ts_candle = c_follow if require_follow else c_trig
                return True, ts_candle["datetime"].strftime("%d-%m %H:%M")

        elif bias == "Bearish":
            sup_level = window["low"].min()
            s1 = c_trig["close"] < sup_level and c_trig["close"] < c_trig["open"]
            s2 = avg_5m_vol == 0 or c_trig["volume"] >= avg_5m_vol * vol_mult_5m
            s3 = (not require_follow) or (c_follow["close"] <= c_trig["close"])
            if s1 and s2 and s3:
                ts_candle = c_follow if require_follow else c_trig
                return True, ts_candle["datetime"].strftime("%d-%m %H:%M")

    return False, None


def scan_5m_general_activity(
    df_5m,
    df_daily=None,
    lookback=10,
    vol_mult=1.3,
    min_pct_change=1.5,
    full_day=True,
):
    if df_5m is None or df_5m.empty or len(df_5m) < lookback + 2:
        return None

    last_date = df_5m["datetime"].dt.date.iloc[-1]
    day_df = df_5m[df_5m["datetime"].dt.date == last_date].reset_index(drop=True)
    if len(day_df) < 3:
        return None

    ref_price = float(day_df["open"].iloc[0])
    if df_daily is not None and not df_daily.empty:
        d_dates = df_daily["datetime"].dt.date
        prev_days = df_daily[d_dates < last_date]
        if not prev_days.empty:
            ref_price = float(prev_days["close"].iloc[-1])
        elif len(df_daily) >= 2:
            ref_price = float(df_daily["close"].iloc[-2])

    cur_latest = day_df.iloc[-1]
    latest_close = float(cur_latest["close"])
    pct_change_latest = ((latest_close - ref_price) / ref_price) * 100.0 if ref_price > 0 else 0.0

    start_i = 2 if full_day else (len(day_df) - 1)
    best_hit = None

    for i in range(len(day_df) - 1, max(1, start_i) - 1, -1):
        cur = day_df.iloc[i]
        win_start = max(0, i - lookback)
        prev_win = day_df.iloc[win_start:i]
        if prev_win.empty:
            continue

        avg_vol = float(prev_win["volume"].mean())
        vol_ratio = round(float(cur["volume"]) / avg_vol, 2) if avg_vol > 0 else 0.0

        c_close = float(cur["close"])
        c_open = float(cur["open"])
        high_break = (c_close > float(prev_win["high"].max())) and (c_close > c_open)
        low_break = (c_close < float(prev_win["low"].min())) and (c_close < c_open)
        bar_pct = ((c_close - ref_price) / ref_price) * 100.0 if ref_price > 0 else 0.0

        vol_ok = vol_ratio >= vol_mult
        move_ok = abs(bar_pct) >= min_pct_change

        if (vol_ok and (high_break or low_break or move_ok)) or (abs(pct_change_latest) >= min_pct_change and i == len(day_df) - 1):
            reasons = []
            if high_break:
                reasons.append(f"{len(prev_win)}-bar High Break")
            if low_break:
                reasons.append(f"{len(prev_win)}-bar Low Break")
            if vol_ok:
                reasons.append(f"5m Vol {vol_ratio}x")
            if abs(pct_change_latest) >= min_pct_change:
                reasons.append(f"{round(pct_change_latest, 2)}% Day Move")

            if not reasons:
                continue

            if low_break or pct_change_latest <= -min_pct_change:
                direction = "🔴 Bearish"
            else:
                direction = "🟢 Bullish"

            best_hit = {
                "Signal": direction,
                "Trigger_Time": cur["datetime"].strftime("%d-%m %H:%M"),
                "LTP": round(latest_close, 2),
                "Day_Chg_%": round(pct_change_latest, 2),
                "5m_Vol_x": vol_ratio,
                "Triggered_By": " | ".join(reasons),
            }
            break

    return best_hit


def run_intraday_5m_scan(active_scan_list, active_cid, active_token, cfg):
    fyers = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
    early_920_945_hits = []
    general_5m_hits = []
    matches_1d_5m = []
    bullish_15_to_5 = []
    bearish_15_to_5 = []

    progress = st.progress(0)
    status_text = st.empty()
    total = len(active_scan_list)

    for idx, (fyers_symbol, short_name, sector) in enumerate(active_scan_list):
        status_text.text(f"ऑटो स्कॅनिंग: {short_name} ({idx + 1}/{total})")
        try:
            df_d = get_candles(fyers, fyers_symbol, "D", 35)
            df_5m = get_candles(fyers, fyers_symbol, "5", 5)
            df_15m = get_candles(fyers, fyers_symbol, "15", 5)

            tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
            bias_filter = cfg["bias_filter"]

            # 0) 9:20 ते 9:45 Early Pre-Breakout Scanner (मोठी मूव्ह होण्याआधीच)
            if not df_5m.empty:
                early_hit = detect_early_breakout_5m(
                    df_5m=df_5m,
                    df_daily=df_d,
                    vol_mult_early=cfg["vol_mult_early"],
                    min_early_move_pct=cfg["min_early_move_pct"],
                    max_move_pct=cfg["max_early_move_pct"],
                    near_level_pct=cfg["near_level_pct"],
                )
                if early_hit:
                    e_is_bull = early_hit["Signal"].startswith("🟢")
                    allow_e = (
                        bias_filter == "दोन्ही (Bullish & Bearish)"
                        or (bias_filter == "फक्त Bullish" and e_is_bull)
                        or (bias_filter == "फक्त Bearish" and not e_is_bull)
                    )
                    if allow_e:
                        early_920_945_hits.append({
                            "Signal": early_hit["Signal"],
                            "Stock": short_name,
                            "Sector": sector,
                            "Time": early_hit["Time"],
                            "LTP": early_hit["LTP"],
                            "Move_%": early_hit["Move_%"],
                            "5m_Vol_x": early_hit["5m_Vol_x"],
                            "Setup_Reason": early_hit["Setup_Reason"],
                            "Chart": tv_url,
                        })

            # 1) Pure 5m Intraday Activity
            if not df_5m.empty:
                gen_hit = scan_5m_general_activity(
                    df_5m=df_5m,
                    df_daily=df_d,
                    lookback=cfg["lookback_5m"],
                    vol_mult=cfg["min_5m_vol"],
                    min_pct_change=cfg["min_5m_pct"],
                    full_day=cfg["is_full_day"],
                )
                if gen_hit:
                    g_is_bull = gen_hit["Signal"].startswith("🟢")
                    allow_g = (
                        bias_filter == "दोन्ही (Bullish & Bearish)"
                        or (bias_filter == "फक्त Bullish" and g_is_bull)
                        or (bias_filter == "फक्त Bearish" and not g_is_bull)
                    )
                    if allow_g:
                        general_5m_hits.append({
                            "Signal": gen_hit["Signal"],
                            "Stock": short_name,
                            "Sector": sector,
                            "LTP": gen_hit["LTP"],
                            "Day_Chg_%": gen_hit["Day_Chg_%"],
                            "5m_Vol_x": gen_hit["5m_Vol_x"],
                            "Trigger_Time": gen_hit["Trigger_Time"],
                            "Triggered_By": gen_hit["Triggered_By"],
                            "Chart": tv_url,
                        })

            # 2) 1D Bias + 15m->5m Breakout + 1D->5m Confirmation
            bias, pattern_name, rel_vol = (None, None, 0.0)
            if not df_d.empty:
                bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=cfg["min_vol_mult"])

            if not df_15m.empty and not df_5m.empty:
                op_ok, op_dir, op_info = check_first_15m_to_next_5m(
                    df_15m, df_5m, bias=bias, any_time_breakout=cfg["anytime_15m_break"]
                )
                if op_ok and op_dir:
                    allow_op = (
                        bias_filter == "दोन्ही (Bullish & Bearish)"
                        or (bias_filter == "फक्त Bullish" and op_dir == "Bullish")
                        or (bias_filter == "फक्त Bearish" and op_dir == "Bearish")
                    )
                    if allow_op:
                        row_item = {
                            "Stock": short_name,
                            "Sector": sector,
                            "1D_Pattern": pattern_name or "5m Momentum Only",
                            "15m_to_5m_Break": op_info,
                            "LTP": round(df_5m["close"].iloc[-1], 2),
                            "1D_Vol": f"{rel_vol}x" if rel_vol > 0 else "-",
                            "Chart": tv_url,
                        }
                        if op_dir == "Bullish":
                            bullish_15_to_5.append(row_item)
                        else:
                            bearish_15_to_5.append(row_item)

            if bias and not df_5m.empty:
                is_bull = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bullish") and bias == "Bullish"
                is_bear = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bearish") and bias == "Bearish"
                if is_bull or is_bear:
                    sig_label = "🟢 Bullish" if bias == "Bullish" else "🔴 Bearish"
                    confirmed, trig_time = check_5min_confirmation(
                        df_5m,
                        bias,
                        full_day=cfg["is_full_day"],
                        vol_mult_5m=cfg["min_5m_vol"],
                        require_follow=cfg["require_5m_follow"],
                    )
                    if confirmed:
                        matches_1d_5m.append({
                            "Signal": sig_label,
                            "Stock": short_name,
                            "Sector": sector,
                            "1D_Pattern": pattern_name,
                            "5m_Confirm_Time": trig_time,
                            "LTP": round(df_5m["close"].iloc[-1], 2),
                            "1D_Vol": f"{rel_vol}x",
                            "Chart": tv_url,
                        })

            if (idx + 1) % 8 == 0:
                time.sleep(0.12)
        except Exception:
            pass
        progress.progress((idx + 1) / total)

    progress.empty()
    status_text.empty()

    return {
        "scan_time": datetime.now(IST).strftime("%d-%b-%Y %I:%M:%S %p IST"),
        "early_920_945": early_920_945_hits,
        "general_5m": general_5m_hits,
        "bull_15_5": bullish_15_to_5,
        "bear_15_5": bearish_15_to_5,
        "matches_1d_5m": matches_1d_5m,
    }


store = load_store()
today_str = datetime.now(IST).strftime("%Y-%m-%d")
is_today_valid = bool(store["access_token"]) and (store["token_date"] == today_str)

if is_today_valid:
    st.success(f"✅ आजचा ({today_str}) Access Token सक्रिय आहे!")
else:
    st.warning("⚠️ आजचा Access Token तयार नाही. खालील १-क्लिक लॉगिन लिंकवरून टोकन जनरेट करा:")

with st.expander("🔑 Fyers Daily Auto-Login & API Settings", expanded=not is_today_valid):
    client_id = st.text_input("Fyers App ID (Client ID)", value=store["client_id"], type="password")
    secret_key = st.text_input("Fyers Secret Key", value=store["secret_key"], type="password")
    redirect_uri = st.text_input("Redirect URI", value=store["redirect_uri"] or DEFAULT_REDIRECT_URI)

    if st.button("💾 API माहिती सेव्ह करा"):
        save_store(client_id, secret_key, redirect_uri, store["access_token"], store["token_date"])
        st.success("API माहिती सेव्ह झाली!")
        st.rerun()

    if client_id.strip() and secret_key.strip():
        try:
            session = fyersModel.SessionModel(
                client_id=client_id.strip(),
                secret_key=secret_key.strip(),
                redirect_uri=redirect_uri.strip(),
                response_type="code",
                grant_type="authorization_code"
            )
            login_url = session.generate_authcode()
            st.markdown(f"### 👉 [पायरी १: येथे क्लिक करून Fyers मध्ये लॉगिन करा]({login_url})")
            st.caption("लॉगिन झाल्यावर ब्राउझरमध्ये उघडलेल्या पेजची संपूर्ण लिंक (URL) कॉपी करा आणि खाली पेस्ट करा.")

            redirect_or_code = st.text_input("पायरी २: लॉगिननंतरची संपूर्ण Redirect URL (किंवा auth_code) येथे पेस्ट करा")

            if st.button("⚡ Access Token Automatic मिळवा आणि सेव्ह करा"):
                if not redirect_or_code.strip():
                    st.error("कृपया लॉगिननंतरची Redirect URL किंवा auth_code पेस्ट करा.")
                else:
                    clean_code = extract_auth_code(redirect_or_code)
                    session.set_token(clean_code)
                    res = session.generate_token()
                    new_token = res.get("access_token", "")
                    if new_token:
                        save_store(client_id, secret_key, redirect_uri, new_token, today_str)
                        st.success("🎉 Access Token यशस्वीरित्या तयार होऊन सेव्ह झाला आहे!")
                        st.rerun()
                    else:
                        st.error(f"टोकन मिळाला नाही. Fyers प्रतिसाद: {res}")
        except Exception as e:
            st.error(f"लॉगिन लिंक तयार करताना एरर: {e}")
    else:
        st.info("लॉगिन लिंक दिसण्यासाठी वर तुमचा Client ID आणि Secret Key टाका.")


fno_list = load_stock_universe("fno_stocks.csv")
n500_csv_path = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
n500_universe = load_stock_universe(n500_csv_path)
st.caption(f"एकूण F&O स्टॉक्स: {len(fno_list)} | Nifty 500 स्टॉक्स: {len(n500_universe)}")

# टॅब क्रमांक: १) 9:20-9:45 Auto Intraday 5m Scanner, २) Index OI Support/Resistance, ३) Nifty 500, ४) News
tab_fno, tab_indices, tab_n500, tab_news = st.tabs([
    "⚡ 9:20–9:45 Auto Intraday 5m Screener",
    "📈 Nifty, BankNifty & Sensex (OI Support & Resistance)",
    "🎯 Nifty 500 Exact Screener",
    "📰 Stock Market News (Mon–Sun)",
])

# ==============================================================================
# TAB 1 (DEFAULT): 9:20 TO 9:45 AUTO-SCANNER + PRE-BREAKOUT 5m SCREENER
# ==============================================================================
with tab_fno:
    st.subheader("⚡ 9:20 ते 9:45 AM ऑटोमॅटिक Intraday 5m Pre-Breakout Screener")
    st.caption(
        "सकाळी 9:20 ते 9:45 दरम्यान दर 5 मिनिटांनी आपोआप स्कॅन करून मोठी इंट्राडे रॅली सुरू होण्यापूर्वीचे "
        "(9:15 ORB ब्रेकआउट / कालच्या High-Low जवळचे / व्हॉल्यूम स्पाइक) स्टॉक्स लगेच दाखवतो."
    )

    auto_col1, auto_col2, auto_col3 = st.columns([2, 1, 1])
    with auto_col1:
        auto_920_945_enabled = st.toggle(
            "🤖 9:20 ते 9:45 AM ऑटो-स्कॅन सुरू ठेवा (दर 5 मिनिटांनी आपोआप अपडेट)",
            value=True,
        )
    with auto_col2:
        auto_outside_window = st.checkbox(
            "9:45 नंतरही दर 5 मिनिटांनी ऑटो-स्कॅन चालू ठेवा",
            value=False,
        )
    with auto_col3:
        manual_5m_scan_btn = st.button("🚀 आताच स्कॅन करा", type="primary", use_container_width=True)

    u_col1, u_col2, u_col3 = st.columns(3)
    with u_col1:
        universe_choice = st.selectbox(
            "कोणत्या यादीत स्कॅन करायचे?",
            ["F&O + Nifty 500 (एकत्रित - सर्व स्टॉक्स)", "फक्त F&O स्टॉक्स (जलद स्कॅन)", "फक्त Nifty 500 स्टॉक्स"],
            index=0
        )
    with u_col2:
        bias_filter = st.selectbox("दिशा निवडा (Direction)", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])
    with u_col3:
        scan_mode = st.selectbox("5m स्कॅन मोड", ["संपूर्ण दिवसभर (Full Last Session)", "फक्त शेवटच्या कॅन्डलवर (Live)"])

    with st.expander("⚙️ 9:20–9:45 Pre-Breakout आणि 5m फिल्टर सेटिंग्ज", expanded=False):
        e1, e2, e3, e4 = st.columns(4)
        with e1:
            vol_mult_early = st.slider("9:20–9:45 व्हॉल्यूम स्पाइक (सरासरीच्या पट)", 1.2, 4.0, 1.8, 0.1)
        with e2:
            min_early_move_pct = st.slider("किमान शुरुआती हालचाल (%)", 0.3, 2.5, 0.7, 0.1)
        with e3:
            max_early_move_pct = st.slider("कमाल हालचाल मर्यादा (% - रॅलीआधी पकडण्यासाठी)", 1.5, 6.0, 3.5, 0.25)
        with e4:
            near_level_pct = st.slider("ब्रेकआउट लेव्हल जवळील अंतर (%)", 0.1, 1.0, 0.35, 0.05)

        f1, f2, f3, f4 = st.columns(4)
        with f1:
            min_5m_pct = st.slider("संपूर्ण दिवस % हालचाल (5m)", 0.5, 5.0, 1.5, 0.25)
        with f2:
            min_5m_vol = st.slider("5m सामान्य व्हॉल्यूम पट", 1.0, 3.0, 1.3, 0.1)
        with f3:
            lookback_5m = st.slider("5m ब्रेकआउट कॅन्डल रेंज (Bars)", 5, 25, 10, 1)
        with f4:
            min_vol_mult = st.slider("1D किमान व्हॉल्यूम पट", 1.0, 3.0, 1.2, 0.1)

        c_opt1, c_opt2 = st.columns(2)
        with c_opt1:
            anytime_15m_break = st.checkbox("पहिल्या 15m कॅन्डलचा ब्रेकआउट दिवसभरात केव्हाही झाला तरी दाखवा", value=True)
        with c_opt2:
            require_5m_follow = st.checkbox("5m ब्रेकआउट नंतर पुढच्या कॅन्डलचे कन्फर्मेशन अनिवार्य ठेवा", value=False)

    if universe_choice.startswith("F&O + Nifty"):
        combined_map = {}
        for sym, sname, sec in fno_list + n500_universe:
            if sym not in combined_map:
                combined_map[sym] = (sym, sname, sec)
        active_scan_list = list(combined_map.values())
    elif universe_choice.startswith("फक्त F&O"):
        active_scan_list = fno_list
    else:
        active_scan_list = n500_universe

    st.caption(f"निवडलेल्या यादीतील एकूण युनिक स्टॉक्स: **{len(active_scan_list)}**")

    scan_cfg = {
        "bias_filter": bias_filter,
        "is_full_day": scan_mode.startswith("संपूर्ण"),
        "vol_mult_early": vol_mult_early,
        "min_early_move_pct": min_early_move_pct,
        "max_early_move_pct": max_early_move_pct,
        "near_level_pct": near_level_pct,
        "min_5m_pct": min_5m_pct,
        "min_5m_vol": min_5m_vol,
        "lookback_5m": lookback_5m,
        "min_vol_mult": min_vol_mult,
        "anytime_15m_break": anytime_15m_break,
        "require_5m_follow": require_5m_follow,
    }

    @st.fragment(run_every=300 if (auto_920_945_enabled or auto_outside_window) else None)
    def auto_5m_scanner_fragment():
        now_ist = datetime.now(IST)
        cur_t = now_ist.time()
        in_morning_window = (dt_time(9, 20) <= cur_t <= dt_time(9, 46))
        is_weekday = now_ist.weekday() < 5  # Mon-Fri

        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not active_token or not active_cid:
            st.warning("⚠️ ऑटो-स्कॅन सुरू होण्यासाठी कृपया वर Fyers Access Token जनरेट करा.")
            return

        # कधी स्कॅन चालवायचा ते ठरवणे
        should_run = False
        run_reason = ""

        if manual_5m_scan_btn:
            should_run = True
            run_reason = "मॅन्युअल स्कॅन"
        elif is_weekday and in_morning_window and auto_920_945_enabled:
            should_run = True
            run_reason = "9:20–9:45 AM ऑटो-स्कॅन"
        elif is_weekday and auto_outside_window and (dt_time(9, 15) <= cur_t <= dt_time(15, 30)):
            should_run = True
            run_reason = "लाइव्ह मार्केट ऑटो-स्कॅन"
        elif "last_5m_scan_result" not in st.session_state:
            # पेज पहिल्यांदा उघडल्यावर एकदा शेवटच्या सत्राचा डेटा आपोआप दाखवणे
            should_run = True
            run_reason = "प्रारंभिक ऑटो-लोड"

        if in_morning_window and is_weekday:
            st.success(f"🟢 **सध्या 9:20 ते 9:45 AM ऑटो-स्कॅन विंडो सक्रिय आहे!** (सध्याची वेळ: {now_ist.strftime('%I:%M:%S %p IST')})")
        else:
            st.info(
                f"🕒 सध्याची वेळ: **{now_ist.strftime('%I:%M:%S %p IST')}** | "
                f"सोम–शुक्र **सकाळी 9:20 ते 9:45 AM** दरम्यान दर 5 मिनिटांनी ऑटो-स्कॅन आपोआप चालेल."
            )

        if should_run:
            st.caption(f"⚙️ सक्रिय मोड: **{run_reason}**...")
            st.session_state["last_5m_scan_result"] = run_intraday_5m_scan(
                active_scan_list=active_scan_list,
                active_cid=active_cid,
                active_token=active_token,
                cfg=scan_cfg,
            )

        res = st.session_state.get("last_5m_scan_result")
        if not res:
            return

        st.caption(f"✅ शेवटचा स्कॅन पूर्ण: **{res['scan_time']}**")

        # ०) सर्वात वर: 9:20 ते 9:45 Pre-Breakout Stocks (मोठी मूव्ह होण्याआधीचे स्टॉक्स)
        st.subheader("🎯 1) 9:20–9:45 AM Pre-Breakout & Early Momentum Stocks (मोठी रॅली सुरू होण्यापूर्वीचे स्टॉक्स)")
        if res["early_920_945"]:
            df_early = pd.DataFrame(res["early_920_945"]).sort_values(by="5m_Vol_x", ascending=False)
            st.success(f"🔥 मोठी मूव्ह देऊ शकणारे **{len(df_early)}** अर्ली-ब्रेकआउट स्टॉक्स सापडले!")
            st.dataframe(
                df_early,
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्याच्या निकषानुसार 9:20–9:45 अर्ली ब्रेकआउट स्टॉक आढळला नाही.")

        st.divider()

        # १) Pure 5m Intraday Activity
        st.subheader("⚡ 2) Pure 5m Intraday Activity (व्हॉल्यूम स्पाइक / रेंज ब्रेकआउट / % मूव्ह)")
        if res["general_5m"]:
            df_gen5 = pd.DataFrame(res["general_5m"]).sort_values(
                by="Day_Chg_%", key=lambda s: s.abs(), ascending=False
            )
            st.success(f"🎉 5-मिनिटांच्या चार्टवर हालचाल असलेले एकूण **{len(df_gen5)}** स्टॉक्स सापडले!")
            st.dataframe(
                df_gen5,
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्या दिलेल्या 5m निकषानुसार कोणताही स्टॉक सापडला नाही.")

        st.divider()

        # २) पहिल्या 15m कॅन्डलचा 5m ब्रेकआउट
        st.subheader("⏱️ 3) पहिल्या 15m कॅन्डल रेंजचा 5m ब्रेकआउट झालेले स्टॉक्स")
        col_b, col_s = st.columns(2)

        with col_b:
            st.markdown("### 🟢 Bullish 15m → 5m ब्रेकआउट")
            if res["bull_15_5"]:
                st.success(f"एकूण {len(res['bull_15_5'])} Bullish स्टॉक्स")
                st.dataframe(
                    pd.DataFrame(res["bull_15_5"]),
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True
                )
            else:
                st.info("सध्या कोणताही Bullish स्टॉक आढळला नाही.")

        with col_s:
            st.markdown("### 🔴 Bearish 15m → 5m ब्रेकडाउन")
            if res["bear_15_5"]:
                st.error(f"एकूण {len(res['bear_15_5'])} Bearish स्टॉक्स")
                st.dataframe(
                    pd.DataFrame(res["bear_15_5"]),
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True
                )
            else:
                st.info("सध्या कोणताही Bearish स्टॉक आढळला नाही.")

        st.divider()

        # ३) 1D Candlestick + 5m कन्फर्मेशन
        st.subheader("🕯️ 4) 1D Candlestick + 5m फॉलो-अप कन्फर्मेशन स्टॉक्स")
        if res["matches_1d_5m"]:
            st.success(f"🎉 एकूण {len(res['matches_1d_5m'])} स्टॉक्समध्ये 1D पॅटर्न + 5m कन्फर्मेशन सापडले!")
            st.dataframe(
                pd.DataFrame(res["matches_1d_5m"]),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True
            )
        else:
            st.info("सध्या 1D पॅटर्न + 5m कन्फर्मेशन निकषानुसार कोणताही स्टॉक सापडला नाही.")

    auto_5m_scanner_fragment()

# ==============================================================================
# TAB 2: NIFTY, BANKNIFTY, SENSEX - CHANGE IN OI SUPPORT & RESISTANCE (15m AUTO)
# ==============================================================================
with tab_indices:
    st.subheader("📈 Nifty 50, BankNifty & Sensex — Change in OI Support & Resistance")
    st.caption("Call Change in OI (Call Writing) वरून Strong Resistance आणि Put Change in OI (Put Writing) वरून Strong Support दर १५ मिनिटांनी ऑटोमॅटिक अपडेट होतो.")

    col_oi1, col_oi2, col_oi3 = st.columns([2, 1, 1])
    with col_oi1:
        auto_refresh_15m = st.toggle("🔄 दर १५ मिनिटांनी ऑटो-अपडेट सुरू ठेवा (Auto-Refresh every 15 mins)", value=True)
    with col_oi2:
        strike_depth = st.selectbox("Strikes Range (±)", [8, 10, 12, 15], index=2)
    with col_oi3:
        manual_oi_refresh = st.button("⚡ आताच अपडेट करा", use_container_width=True)

    @st.fragment(run_every=900 if auto_refresh_15m else None)
    def render_indices_oi_dashboard():
        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()
        now_label = datetime.now(IST).strftime("%d-%b-%Y %I:%M:%S %p IST")

        if not active_token or not active_cid:
            st.warning("⚠️ Live Option Chain डेटा मिळवण्यासाठी कृपया वर जाऊन Fyers Access Token जनरेट करा.")
            return

        st.info(f"🕒 शेवटचा अपडेट: **{now_label}** (पुढील ऑटो-अपडेट १५ मिनिटांनी)")
        fyers_oi = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")

        indices_config = [
            ("NIFTY 50", "NSE:NIFTY50-INDEX"),
            ("BANKNIFTY", "NSE:NIFTYBANK-INDEX"),
            ("SENSEX", "BSE:SENSEX-INDEX"),
        ]

        cols = st.columns(3)
        detailed_tables = {}

        for idx_i, (label, sym) in enumerate(indices_config):
            with cols[idx_i]:
                st.markdown(f"### {label}")
                summary, err = fetch_index_oi_sr(fyers_oi, sym, strike_count=strike_depth)
                if err:
                    st.error(f"{label}: {err}")
                else:
                    st.metric(label="Spot LTP", value=f"{summary['spot']:,.2f}", delta=summary["trend"])
                    res_msg = (
                        f"🔴 **Resistance 1:** {int(summary['resistance_1']):,}  \n"
                        f"(CE Chg OI: {summary['res1_chg_oi']:+,} | R2: {int(summary['resistance_2']):,})"
                    )
                    sup_msg = (
                        f"🟢 **Support 1:** {int(summary['support_1']):,}  \n"
                        f"(PE Chg OI: {summary['sup1_chg_oi']:+,} | S2: {int(summary['support_2']):,})"
                    )
                    st.error(res_msg)
                    st.success(sup_msg)
                    st.caption(f"Chg OI PCR: **{summary['pcr_chg']}** | Total CE Chg: {summary['total_ce_chg']:+,} | PE Chg: {summary['total_pe_chg']:+,}")
                    detailed_tables[label] = summary["df_oc"]

        if detailed_tables:
            st.divider()
            st.markdown("#### 📊 Strike-wise Change in OI तक्ता")
            sub_tabs = st.tabs(list(detailed_tables.keys()))
            for s_tab, (label, df_oc) in zip(sub_tabs, detailed_tables.items()):
                with s_tab:
                    st.dataframe(df_oc, use_container_width=True, hide_index=True)

    render_indices_oi_dashboard()

# ==============================================================================
# TAB 3: NIFTY 500 EXACT SCREENER (5-RULE TECHNICAL SETUP)
# ==============================================================================
with tab_n500:
    st.subheader("🎯 Nifty 500 Exact Stock Screener")
    st.caption(
        "नियम: १) कालचा Low 200 EMA किंवा 50 EMA च्या २% च्या आत व क्लोज सपोर्टवर | "
        "२) कालची हिरवी कॅन्डल (Hammer / Bullish Engulfing) | "
        "३) आजचा Close > कालचा High | "
        "४) आजचा Volume > 20 SMA Volume | "
        "५) कालचा RSI(14) ३०–४८, आजचा RSI वाढलेला व 10 EMA > 30 EMA"
    )

    with st.expander("⚙️ Screener Parameters", expanded=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            min_price = st.number_input("Min Price (₹)", min_value=1.0, value=50.0, step=10.0, key="n500_min_p")
            max_price = st.number_input("Max Price (₹)", min_value=10.0, value=50000.0, step=500.0, key="n500_max_p")
        with c2:
            min_vol_ratio = st.slider("Min Volume Multiplier (vs 20 SMA)", 1.0, 5.0, 1.0, 0.1, key="n500_vol")
            support_tol_pct = st.slider("EMA Support Tolerance (%)", 0.5, 5.0, 2.0, 0.25, key="n500_ret")
        with c3:
            min_turnover_cr = st.number_input("Min Turnover (₹ Cr)", min_value=0.1, value=5.0, step=1.0, key="n500_turn")
            exclude_bearish = st.checkbox("Bearish News वगळा", value=True, key="n500_bear")

    n500_list = n500_universe
    st.caption(f"Loaded Nifty 500 Stocks: {len(n500_list)} ({n500_csv_path})")

    if st.button("🔍 Scan Nifty 500", type="primary", key="n500_scan_btn"):
        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not active_token or not active_cid:
            st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token सेट करा.")
        elif not n500_list:
            st.warning("`nifty500_stocks.csv` किंवा `ind_nifty500list.csv` फाइल सापडली नाही. ती GitHub रिपॉझिटरीमध्ये `app.py` सोबत ठेवा.")
        else:
            fyers_client = fyersModel.FyersModel(
                client_id=active_cid, is_async=False, token=active_token, log_path=""
            )
            errors = []
            results = []
            progress = st.progress(0)
            status_box = st.empty()
            total = len(n500_list)

            for idx, item in enumerate(n500_list, start=1):
                sym = item[0] if isinstance(item, (tuple, list)) else str(item)
                short_name = item[1] if isinstance(item, (tuple, list)) and len(item) > 1 else sym
                status_box.text(f"Scanning: {short_name} ({idx}/{total})")
                try:
                    df_sym = fetch_fyers_history_df(fyers_client, sym, resolution="D", days_back=320)
                    if df_sym is None or df_sym.empty:
                        continue
                    row = evaluate_nifty500_stock(
                        symbol=sym,
                        df=df_sym,
                        min_price=min_price,
                        max_price=max_price,
                        min_vol_ratio=min_vol_ratio,
                        min_turnover=min_turnover_cr * 1_00_00_000,
                        support_tol=support_tol_pct / 100.0,
                    )
                    if row:
                        if exclude_bearish and str(row.get("News Sentiment", "")).startswith("🔴 Bearish"):
                            continue
                        row["Stock"] = short_name
                        results.append(row)
                except Exception as e:
                    if len(errors) < 5:
                        errors.append(f"{sym}: {e}")

                if idx % 10 == 0:
                    time.sleep(0.2)
                progress.progress(idx / total)

            progress.empty()
            status_box.empty()

            if errors:
                st.warning("काही स्टॉक्स स्कॅन करताना एरर आले:")
                for err in errors:
                    st.code(err)

            if results:
                df_res = pd.DataFrame(results)
                cols_order = [
                    "Stock", "Close", "Prev_High", "Support_EMA", "Yest_Pattern",
                    "RSI_Yest_to_Now", "Vol_Spike_x", "Turnover_Cr", "News Sentiment", "Chart"
                ]
                df_res = df_res[[c for c in cols_order if c in df_res.columns]]
                st.success(f"सर्व ५ अटी पूर्ण करणारे {len(df_res)} स्टॉक्स सापडले.")
                st.dataframe(
                    df_res,
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True
                )
            else:
                st.info("सध्याच्या पॅरामीटर्सनुसार कोणताही स्टॉक जुळला नाही.")

# ==============================================================================
# TAB 4 (LAST): NEWS TAB (MONDAY TO SUNDAY STOCK MARKET UPDATES - ENGLISH ONLY)
# ==============================================================================
with tab_news:
    st.subheader("📰 Monday to Sunday Stock Market News Updates (English)")
    st.markdown("या टॅबमध्ये **सोमवार ते रविवार (संपूर्ण ७ दिवसांच्या)** स्टॉक मार्केट आणि F&O स्टॉक्सच्या ताज्या बातम्या English मध्ये तपासल्या जातात.")

    col_n1, col_n2 = st.columns([2, 1])
    with col_n1:
        news_limit = st.slider("किती F&O स्टॉक्सच्या सोमवार ते रविवार बातम्या तपासायच्या?", 20, len(fno_list), min(60, len(fno_list)), 10)
    with col_n2:
        sentiment_choice = st.selectbox("Sentiment Filter", ["All (Bullish, Bearish & Neutral)", "Bullish Only", "Bearish Only"])

    if st.button("📰 सोमवार ते रविवार स्टॉक मार्केट न्यूज स्कॅन करा", type="primary"):
        all_news_hits = []
        progress_n = st.progress(0)
        status_n = st.empty()

        market_news = fetch_stock_news("Indian Stock Market Nifty Sensex", days_window=7)
        if market_news:
            st.markdown("### 🌐 Broad Market Updates (Mon–Sun)")
            for mn in market_news[:6]:
                st.markdown(
                    f"- **{mn['sentiment']}** ({mn['published']} | *{mn['source']}*): **{mn['title']}** — [Read Full Article]({mn['eng_link']})"
                )
            st.divider()

        target_stocks = fno_list[:news_limit]
        for idx, (_, short_name, sector) in enumerate(target_stocks):
            status_n.text(f"Fetching Mon–Sun news: {short_name} ({idx + 1}/{len(target_stocks)})")
            news_items = fetch_stock_news(short_name, days_window=7)
            if news_items:
                bull_cnt = sum(1 for n in news_items if "Bullish" in n["sentiment"])
                bear_cnt = sum(1 for n in news_items if "Bearish" in n["sentiment"])

                if bull_cnt > bear_cnt:
                    outlook = "🟢 Bullish"
                elif bear_cnt > bull_cnt:
                    outlook = "🔴 Bearish"
                else:
                    outlook = "⚪ Neutral / Mixed"

                if sentiment_choice == "Bullish Only" and not outlook.startswith("🟢"):
                    progress_n.progress((idx + 1) / len(target_stocks))
                    continue
                if sentiment_choice == "Bearish Only" and not outlook.startswith("🔴"):
                    progress_n.progress((idx + 1) / len(target_stocks))
                    continue

                all_news_hits.append({
                    "Sentiment": outlook,
                    "Stock": short_name,
                    "Sector": sector,
                    "Source": news_items[0]["source"],
                    "Published_IST": news_items[0]["published"],
                    "Top_Headline": news_items[0]["title"],
                    "Read_Article": news_items[0]["eng_link"],
                    "All_News": news_items
                })
            progress_n.progress((idx + 1) / len(target_stocks))

        status_n.text("सोमवार ते रविवार बातम्यांचे स्कॅनिंग पूर्ण झाले.")
        if all_news_hits:
            st.success(f"📌 सोमवार ते रविवारच्या बातम्या असलेले {len(all_news_hits)} स्टॉक्स सापडले!")
            summary_df = pd.DataFrame(all_news_hits)[[
                "Sentiment", "Stock", "Sector", "Source", "Published_IST",
                "Top_Headline", "Read_Article"
            ]]
            st.dataframe(
                summary_df,
                column_config={
                    "Read_Article": st.column_config.LinkColumn("Article Link", display_text="Read Full (EN)")
                },
                use_container_width=True,
                hide_index=True
            )

            st.subheader("सविस्तर बातम्या (English)")
            for item in all_news_hits:
                with st.expander(f"{item['Sentiment']} | {item['Stock']} ({item['Sector']})", expanded=False):
                    for n in item["All_News"]:
                        line_md = (
                            f"- **{n['sentiment']}** ({n['published']} | *{n['source']}*): **{n['title']}**  \n"
                            f"  👉 [Read Full Article (English)]({n['eng_link']})"
                        )
                        st.markdown(line_md)
        else:
            st.info("निवडलेल्या निकषांनुसार सोमवार ते रविवारच्या कालावधीतील बातम्या आढळल्या नाहीत.")
