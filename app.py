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
ALERT_STATE_FILE = "bg_alerts_state.json"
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
        "token_date": "",
        "telegram_bot_token": st.secrets.get("TELEGRAM_BOT_TOKEN", "") if "TELEGRAM_BOT_TOKEN" in st.secrets else "",
        "telegram_chat_id": st.secrets.get("TELEGRAM_CHAT_ID", "") if "TELEGRAM_CHAT_ID" in st.secrets else "",
        "ntfy_topic": st.secrets.get("NTFY_TOPIC", "") if "NTFY_TOPIC" in st.secrets else "",
    }
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                for k in ["client_id", "secret_key", "redirect_uri", "access_token", "token_date", "telegram_bot_token", "telegram_chat_id", "ntfy_topic"]:
                    if saved.get(k):
                        data[k] = saved[k]
        except Exception:
            pass
    return data


def save_store(client_id, secret_key, redirect_uri, access_token, token_date, telegram_bot_token="", telegram_chat_id="", ntfy_topic=""):
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "client_id": client_id.strip(),
            "secret_key": secret_key.strip(),
            "redirect_uri": redirect_uri.strip(),
            "access_token": access_token.strip(),
            "token_date": token_date,
            "telegram_bot_token": telegram_bot_token.strip(),
            "telegram_chat_id": telegram_chat_id.strip(),
            "ntfy_topic": ntfy_topic.strip(),
        }, f)


def send_telegram_alert(bot_token, chat_id, message):
    if not bot_token or not chat_id:
        return False, "Telegram Bot Token किंवा Chat ID दिलेला नाही."
    try:
        url = f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage"
        resp = requests.post(
            url,
            json={
                "chat_id": chat_id.strip(),
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=10,
        )
        if resp.status_code == 200 and resp.json().get("ok"):
            return True, "Sent"
        return False, resp.text
    except Exception as e:
        return False, str(e)


def send_mobile_push_alert(ntfy_topic, title, message):
    if not ntfy_topic:
        return False, "ntfy Topic दिलेला नाही."
    try:
        clean_topic = ntfy_topic.strip().replace("https://ntfy.sh/", "").strip("/")
        url = f"https://ntfy.sh/{clean_topic}"
        resp = requests.post(
            url,
            data=message.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Priority": "high",
                "Tags": "chart_with_upwards_trend",
            },
            timeout=10,
        )
        if resp.status_code in (200, 204):
            return True, "Sent"
        return False, resp.text
    except Exception as e:
        return False, str(e)


def load_alert_state():
    today_key = datetime.now(IST).strftime("%Y-%m-%d")
    default_state = {"date": today_key, "sent_keys": [], "alerts": []}
    if os.path.exists(ALERT_STATE_FILE):
        try:
            with open(ALERT_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("date") == today_key:
                    return data
        except Exception:
            pass
    return default_state


def save_alert_state(state):
    with open(ALERT_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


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


def detect_daily_candlestick(df_daily, min_vol_mult=1.3):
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


def check_first_15m_to_next_5m(df_15m, df_5m, bias):
    if df_15m.empty or df_5m.empty or bias not in ("Bullish", "Bearish"):
        return False, None

    last_day = df_15m["datetime"].dt.date.iloc[-1]
    d15_day = df_15m[df_15m["datetime"].dt.date == last_day]
    d5_day = df_5m[df_5m["datetime"].dt.date == last_day]

    if d15_day.empty or d5_day.empty:
        return False, None

    c15 = d15_day.iloc[0]
    after_930 = d5_day[d5_day["datetime"].dt.strftime("%H:%M") >= "09:30"]
    if after_930.empty:
        return False, None

    c5_next = after_930.iloc[0]

    if bias == "Bullish":
        ok = (c15["close"] >= c15["open"]) and (c5_next["close"] > c15["high"]) and (c5_next["close"] > c5_next["open"])
    else:
        ok = (c15["close"] <= c15["open"]) and (c5_next["close"] < c15["low"]) and (c5_next["close"] < c5_next["open"])

    if ok:
        info = f"{last_day.strftime('%d-%m')} | 15m Cl: {round(c15['close'], 2)} -> 5m(09:35) Cl: {round(c5_next['close'], 2)}"
        return True, info
    return False, None


def check_5min_confirmation(df_5m, bias, full_day=True):
    if len(df_5m) < 15 or bias not in ("Bullish", "Bearish"):
        return False, None

    if not full_day:
        indices = [len(df_5m) - 2]
    else:
        last_date = df_5m["datetime"].dt.date.iloc[-1]
        today_mask = df_5m["datetime"].dt.date == last_date
        day_indices = df_5m.index[today_mask].tolist()
        indices = [i for i in day_indices if 10 <= i <= len(df_5m) - 2]

    for i in reversed(indices):
        window = df_5m.iloc[i - 10:i]
        avg_5m_vol = window["volume"].mean()
        c_trig = df_5m.iloc[i]
        c_follow = df_5m.iloc[i + 1]

        if bias == "Bullish":
            res_level = window["high"].max()
            b1 = c_trig["close"] > res_level and c_trig["close"] > c_trig["open"]
            b2 = avg_5m_vol == 0 or c_trig["volume"] > avg_5m_vol * 1.3
            b3 = c_follow["close"] >= c_trig["close"]
            if b1 and b2 and b3:
                return True, c_follow["datetime"].strftime("%d-%m %H:%M")

        elif bias == "Bearish":
            sup_level = window["low"].min()
            s1 = c_trig["close"] < sup_level and c_trig["close"] < c_trig["open"]
            s2 = avg_5m_vol == 0 or c_trig["volume"] > avg_5m_vol * 1.3
            s3 = c_follow["close"] <= c_trig["close"]
            if s1 and s2 and s3:
                return True, c_follow["datetime"].strftime("%d-%m %H:%M")

    return False, None


def detect_pre_momentum_5m(
    df_5m,
    df_daily=None,
    vol_mult=1.5,
    squeeze_pct=1.2,
    near_level_pct=0.45,
    min_rsi_5m=52.0,
    require_vwap_ema=True,
    require_orb_or_pdhl_vol=True,
):
    """
    मोठी इंट्राडे मूव्ह सुरू होण्यापूर्वीच संभाव्य स्टॉक्स शोधणारे प्री-मोमेंटम पॅरामीटर्स:
    1. Volume Build-up: 5m व्हॉल्यूम वाढत आहे (>= vol_mult)
    2. Narrow Range / Squeeze: मागील काही 5m कॅन्डल्सची रेंज आकुंचन पावलेली (<= squeeze_pct)
    3. VWAP & Intraday 9/20 EMA Alignment: रेंज संकोचासोबत किंमत VWAP आणि 9/20 EMA च्या वर (Bullish) किंवा खाली (Bearish) टिकून राहणे
    4. Previous Day High/Low किंवा Opening Range (9:15–9:20) जवळ व्हॉल्यूम उडी
    5. Early RSI Shift: 5m RSI(14) वाढता व थ्रेशोल्डपेक्षा जास्त/कमी
    """
    if df_5m is None or df_5m.empty or len(df_5m) < 25:
        return None

    df_calc = df_5m.copy()
    df_calc["RSI_5m"] = compute_rsi(df_calc["close"], 14)
    df_calc["EMA_9"] = df_calc["close"].ewm(span=9, adjust=False).mean()
    df_calc["EMA_20"] = df_calc["close"].ewm(span=20, adjust=False).mean()

    last_date = df_calc["datetime"].dt.date.iloc[-1]
    day_df = df_calc[df_calc["datetime"].dt.date == last_date].reset_index(drop=True)
    if len(day_df) < 3:
        return None

    # Intraday VWAP गणना (फक्त आजच्या सत्राच्या कॅन्डल्सवरून)
    typical_price = (day_df["high"] + day_df["low"] + day_df["close"]) / 3.0
    cum_pv = (typical_price * day_df["volume"]).cumsum()
    cum_vol = day_df["volume"].cumsum().replace(0, float("nan"))
    day_df["VWAP"] = (cum_pv / cum_vol).fillna(day_df["close"])

    # Opening Range (9:15–9:20 ची पहिली 5m कॅन्डल)
    orb_bar = day_df.iloc[0]
    orb_high = float(orb_bar["high"])
    orb_low = float(orb_bar["low"])

    cur = day_df.iloc[-1]
    prev_bars = day_df.iloc[-7:-1] if len(day_df) >= 7 else day_df.iloc[:-1]
    if prev_bars.empty:
        return None

    avg_vol = float(prev_bars["volume"].mean())
    cur_vol = float(cur["volume"])
    vol_ratio = round(cur_vol / avg_vol, 2) if avg_vol > 0 else 0.0

    # रेंज संकोच (Consolidation Range %)
    cons_high = float(prev_bars["high"].max())
    cons_low = float(prev_bars["low"].min())
    cons_range_pct = ((cons_high - cons_low) / cons_low) * 100.0 if cons_low > 0 else 999.0

    c_close = float(cur["close"])
    c_open = float(cur["open"])
    rsi_now = float(cur["RSI_5m"])
    rsi_prev = float(day_df.iloc[-2]["RSI_5m"])
    vwap_now = float(cur["VWAP"])
    ema9_now = float(cur["EMA_9"])
    ema20_now = float(cur["EMA_20"])

    # मागील दिवसाचा High / Low
    pdh, pdl = None, None
    if df_daily is not None and not df_daily.empty:
        prev_d = df_daily[df_daily["datetime"].dt.date < last_date]
        if not prev_d.empty:
            pdh = float(prev_d["high"].iloc[-1])
            pdl = float(prev_d["low"].iloc[-1])

    # महत्त्वाच्या लेव्हल्सजवळची स्थिती (Range High/Low, 9:15–9:20 ORB High/Low, Previous Day High/Low)
    dist_cons_high = ((cons_high - c_close) / cons_high) * 100.0 if cons_high > 0 else 999.0
    dist_cons_low = ((c_close - cons_low) / cons_low) * 100.0 if cons_low > 0 else 999.0

    near_orb_high = orb_high > 0 and (-0.30 <= ((orb_high - c_close) / orb_high) * 100.0 <= near_level_pct)
    near_orb_low = orb_low > 0 and (-0.30 <= ((c_close - orb_low) / orb_low) * 100.0 <= near_level_pct)

    near_pdh = pdh is not None and pdh > 0 and (-0.30 <= ((pdh - c_close) / pdh) * 100.0 <= near_level_pct)
    near_pdl = pdl is not None and pdl > 0 and (-0.30 <= ((c_close - pdl) / pdl) * 100.0 <= near_level_pct)

    is_squeeze = cons_range_pct <= squeeze_pct
    vol_building = vol_ratio >= vol_mult

    # VWAP व Intraday 9/20 EMA वर/खाली टिकून राहण्याची अट
    bull_vwap_ema_ok = (c_close > vwap_now) and (c_close >= ema9_now) and (ema9_now >= ema20_now * 0.998)
    bear_vwap_ema_ok = (c_close < vwap_now) and (c_close <= ema9_now) and (ema9_now <= ema20_now * 1.002)

    # PDH/PDL किंवा ORB 9:15-9:20 जवळ व्हॉल्यूम उडी
    bull_orb_or_pdh = near_orb_high or near_pdh
    bear_orb_or_pdl = near_orb_low or near_pdl

    # Bullish Pre-Momentum
    bull_level_ok = bull_orb_or_pdh if require_orb_or_pdhl_vol else ((-0.25 <= dist_cons_high <= near_level_pct) or bull_orb_or_pdh)
    bull_trend_ok = (not require_vwap_ema) or bull_vwap_ema_ok
    bull_momentum = (c_close >= c_open) and (rsi_now >= min_rsi_5m) and (rsi_now >= rsi_prev)

    if vol_building and is_squeeze and bull_level_ok and bull_trend_ok and bull_momentum:
        reasons = [f"Vol {vol_ratio}x", f"Range {round(cons_range_pct, 2)}%", f"RSI {round(rsi_now, 1)}"]
        if bull_vwap_ema_ok:
            reasons.append("Above VWAP & 9/20 EMA")
        if near_orb_high:
            reasons.append("9:15–9:20 ORB High Zone")
        if near_pdh:
            reasons.append("Prev Day High Zone")
        if not bull_orb_or_pdh and (-0.25 <= dist_cons_high <= near_level_pct):
            reasons.append("Near Range High")
        return {
            "Signal": "🟢 Pre-Bullish",
            "Time": cur["datetime"].strftime("%H:%M"),
            "LTP": round(c_close, 2),
            "VWAP": round(vwap_now, 2),
            "5m_Vol_x": vol_ratio,
            "Range_%": round(cons_range_pct, 2),
            "RSI_5m": round(rsi_now, 1),
            "Setup": " | ".join(reasons),
        }

    # Bearish Pre-Momentum
    bear_level_ok = bear_orb_or_pdl if require_orb_or_pdhl_vol else ((-0.25 <= dist_cons_low <= near_level_pct) or bear_orb_or_pdl)
    bear_trend_ok = (not require_vwap_ema) or bear_vwap_ema_ok
    bear_momentum = (c_close <= c_open) and (rsi_now <= (100.0 - min_rsi_5m)) and (rsi_now <= rsi_prev)

    if vol_building and is_squeeze and bear_level_ok and bear_trend_ok and bear_momentum:
        reasons = [f"Vol {vol_ratio}x", f"Range {round(cons_range_pct, 2)}%", f"RSI {round(rsi_now, 1)}"]
        if bear_vwap_ema_ok:
            reasons.append("Below VWAP & 9/20 EMA")
        if near_orb_low:
            reasons.append("9:15–9:20 ORB Low Zone")
        if near_pdl:
            reasons.append("Prev Day Low Zone")
        if not bear_orb_or_pdl and (-0.25 <= dist_cons_low <= near_level_pct):
            reasons.append("Near Range Low")
        return {
            "Signal": "🔴 Pre-Bearish",
            "Time": cur["datetime"].strftime("%H:%M"),
            "LTP": round(c_close, 2),
            "VWAP": round(vwap_now, 2),
            "5m_Vol_x": vol_ratio,
            "Range_%": round(cons_range_pct, 2),
            "RSI_5m": round(rsi_now, 1),
            "Setup": " | ".join(reasons),
        }

    return None


def run_background_alert_cycle(
    stock_universe,
    cid,
    token,
    tg_token,
    tg_chat_id,
    ntfy_topic,
    min_vol_mult=1.3,
    enable_1d_5m_confirm=False,
    enable_pre_momentum=True,
    pre_vol_mult=1.5,
    pre_squeeze_pct=1.2,
    pre_near_pct=0.45,
    pre_min_rsi=52.0,
    require_vwap_ema=True,
    require_orb_or_pdhl_vol=True,
):
    if not cid or not token:
        return 0, "Fyers API / Token उपलब्ध नाही."

    fyers = fyersModel.FyersModel(client_id=cid, is_async=False, token=token, log_path="")
    state = load_alert_state()
    sent_set = set(state.get("sent_keys", []))
    new_count = 0

    for fyers_symbol, short_name, sector in stock_universe:
        try:
            df_d = get_candles(fyers, fyers_symbol, "D", 45)
            df_5m = get_candles(fyers, fyers_symbol, "5", 7)
            df_15m = get_candles(fyers, fyers_symbol, "15", 7)

            if df_5m.empty:
                continue

            tv_link = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
            ltp = round(float(df_5m["close"].iloc[-1]), 2)

            if enable_pre_momentum:
                pre_hit = detect_pre_momentum_5m(
                    df_5m=df_5m,
                    df_daily=df_d,
                    vol_mult=pre_vol_mult,
                    squeeze_pct=pre_squeeze_pct,
                    near_level_pct=pre_near_pct,
                    min_rsi_5m=pre_min_rsi,
                    require_vwap_ema=require_vwap_ema,
                    require_orb_or_pdhl_vol=require_orb_or_pdhl_vol,
                )
                if pre_hit:
                    p_bias = "Bullish" if pre_hit["Signal"].startswith("🟢") else "Bearish"
                    dedup_key = f"{short_name}|{p_bias}|PreMom|{pre_hit['Time']}"
                    if dedup_key not in sent_set:
                        tg_text = (
                            f"<b>⚡ {pre_hit['Signal']} Alert: {short_name}</b> ({sector})\n"
                            f"LTP: <b>₹{pre_hit['LTP']}</b> | VWAP: ₹{pre_hit['VWAP']} | Time: {pre_hit['Time']}\n"
                            f"Setup: {pre_hit['Setup']}\n"
                            f"<a href='{tv_link}'>Open Chart</a>"
                        )
                        push_title = f"{pre_hit['Signal']}: {short_name} ₹{pre_hit['LTP']}"
                        push_body = f"{pre_hit['Setup']} ({pre_hit['Time']})"
                        send_telegram_alert(tg_token, tg_chat_id, tg_text)
                        send_mobile_push_alert(ntfy_topic, push_title, push_body)
                        sent_set.add(dedup_key)
                        new_count += 1
                        state["alerts"].insert(0, {
                            "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                            "stock": short_name,
                            "bias": pre_hit["Signal"],
                            "ltp": pre_hit["LTP"],
                            "detail": pre_hit["Setup"],
                        })
                        state["alerts"] = state["alerts"][:50]

            if enable_1d_5m_confirm and not df_d.empty:
                bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=min_vol_mult)
                if bias:
                    confirmed, trig_time = check_5min_confirmation(df_5m, bias, full_day=True)
                    op_ok, op_info = check_first_15m_to_next_5m(df_15m, df_5m, bias)

                    if confirmed or op_ok:
                        tag_type = "5m_Confirm" if confirmed else "15m_to_5m"
                        dedup_key = f"{short_name}|{bias}|{tag_type}|{trig_time or op_info}"
                        if dedup_key not in sent_set:
                            detail_str = f"5m Confirm: {trig_time}" if confirmed else f"15m->5m: {op_info}"
                            tg_text = (
                                f"<b>{'🟢 Bullish' if bias == 'Bullish' else '🔴 Bearish'} Alert: {short_name}</b> ({sector})\n"
                                f"LTP: <b>₹{ltp}</b> | 1D Vol: <b>{rel_vol}x</b>\n"
                                f"Pattern: {pattern_name} | {detail_str}\n"
                                f"<a href='{tv_link}'>Open Chart</a>"
                            )
                            push_title = f"{'BULLISH' if bias == 'Bullish' else 'BEARISH'}: {short_name} ₹{ltp}"
                            push_body = f"{pattern_name} | 1D Vol {rel_vol}x | {detail_str}"

                            send_telegram_alert(tg_token, tg_chat_id, tg_text)
                            send_mobile_push_alert(ntfy_topic, push_title, push_body)

                            sent_set.add(dedup_key)
                            new_count += 1
                            state["alerts"].insert(0, {
                                "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                                "stock": short_name,
                                "bias": bias,
                                "ltp": ltp,
                                "detail": detail_str,
                            })
                            state["alerts"] = state["alerts"][:50]
        except Exception:
            pass

    state["sent_keys"] = list(sent_set)
    save_alert_state(state)
    return new_count, "OK"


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
        save_store(
            client_id, secret_key, redirect_uri, store["access_token"], store["token_date"],
            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""), store.get("ntfy_topic", "")
        )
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
                        save_store(
                            client_id, secret_key, redirect_uri, new_token, today_str,
                            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""), store.get("ntfy_topic", "")
                        )
                        st.success("🎉 Access Token यशस्वीरित्या तयार होऊन सेव्ह झाला आहे!")
                        st.rerun()
                    else:
                        st.error(f"टोकन मिळाला नाही. Fyers प्रतिसाद: {res}")
        except Exception as e:
            st.error(f"लॉगिन लिंक तयार करताना एरर: {e}")
    else:
        st.info("लॉगिन लिंक दिसण्यासाठी वर तुमचा Client ID आणि Secret Key टाका.")


with st.expander("📲 Background Mobile & Telegram Notification Settings (स्क्रीनवर नसतानाही अलर्ट)", expanded=False):
    st.caption("तुम्ही दुसरे अ‍ॅप्स वापरत असताना किंवा स्क्रीन बंद असतानाही नवीन अलर्ट Telegram आणि मोबाईल नोटिफिकेशन विंडोमध्ये (ntfy) येण्यासाठी खालील माहिती सेव्ह करा.")
    tg_token_in = st.text_input("Telegram Bot Token", value=store.get("telegram_bot_token", ""), type="password")
    tg_chat_in = st.text_input("Telegram Chat ID", value=store.get("telegram_chat_id", ""))
    ntfy_topic_in = st.text_input("Mobile Notification Topic (ntfy.sh topic name, उदा. bharat-market-nitin)", value=store.get("ntfy_topic", ""))

    col_n_btn1, col_n_btn2 = st.columns(2)
    with col_n_btn1:
        if st.button("💾 Notification सेटिंग्ज सेव्ह करा"):
            save_store(
                store["client_id"], store["secret_key"], store["redirect_uri"],
                store["access_token"], store["token_date"],
                tg_token_in, tg_chat_in, ntfy_topic_in
            )
            st.success("Notification सेटिंग्ज सेव्ह झाली!")
            st.rerun()
    with col_n_btn2:
        if st.button("🔔 Test Notification पाठवा"):
            ok_tg, msg_tg = send_telegram_alert(tg_token_in, tg_chat_in, "🔔 <b>Bharat Market</b>: Telegram Background Alert Test यशस्वी!")
            ok_pu, msg_pu = send_mobile_push_alert(ntfy_topic_in, "Bharat Market Alert", "मोबाईल नोटिफिकेशन विंडो टेस्ट यशस्वी!")
            st.info(f"Telegram: {'✅ ' + msg_tg if ok_tg else '⚠️ ' + msg_tg} | Mobile Push: {'✅ ' + msg_pu if ok_pu else '⚠️ ' + msg_pu}")


stock_list = load_stock_universe("fno_stocks.csv")
st.caption(f"एकूण F&O स्टॉक्स: {len(stock_list)}")

tab_indices, tab_fno, tab_n500, tab_news = st.tabs([
    "📈 Nifty, BankNifty & Sensex (OI Support & Resistance)",
    "🕯️ FnO (1D Candlestick + 5m Confirmation)",
    "🎯 Nifty 500 Exact Screener",
    "📰 Stock Market News (Mon–Sun)",
])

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

with tab_fno:
    col1, col2, col3 = st.columns(3)
    with col1:
        min_vol_mult = st.slider("1D किमान व्हॉल्यूम (सरासरीच्या पट)", 1.0, 3.0, 1.3, 0.1)
    with col2:
        bias_filter = st.selectbox("दिशा निवडा (Direction)", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])
    with col3:
        scan_mode = st.selectbox("5m कन्फर्मेशन मोड", ["संपूर्ण दिवसभर (Full Last Session)", "फक्त शेवटच्या १० मिनिटांत (Live)"])

    st.markdown("#### ⚡ मोठी मूव्ह होण्याआधीचे Pre-Momentum पॅरामीटर्स (5m)")
    p1, p2, p3, p4 = st.columns(4)
    with p1:
        pre_vol_mult = st.slider("5m व्हॉल्यूम बिल्ड-अप (x)", 1.1, 3.5, 1.5, 0.1)
    with p2:
        pre_squeeze_pct = st.slider("रेंज संकोच मर्यादा (%)", 0.4, 3.0, 1.2, 0.1)
    with p3:
        pre_near_pct = st.slider("PDH/PDL किंवा ORB जवळील अंतर (%)", 0.1, 1.5, 0.45, 0.05)
    with p4:
        pre_min_rsi = st.slider("5m RSI थ्रेशोल्ड", 50.0, 65.0, 52.0, 1.0)

    opt_c1, opt_c2 = st.columns(2)
    with opt_c1:
        enable_pre_momentum = st.checkbox("⚡ Pre-Momentum स्टॉक्स शोधा (रेंज संकोच + व्हॉल्यूम + की-लेव्हल जवळ)", value=True)
        require_vwap_ema = st.checkbox("📊 VWAP व 9/20 Intraday EMA वर/खाली टिकून राहण्याची अट लागू करा", value=True)
    with opt_c2:
        enable_1d_5m_confirm = st.checkbox("🕯️ 1D Candlestick + 5m फॉलो-अप कन्फर्मेशन स्टॉक्स दाखवा (ऐच्छिक)", value=False)
        require_orb_or_pdhl_vol = st.checkbox("🎯 Previous Day High/Low किंवा 9:15–9:20 ORB जवळ व्हॉल्यूम आवश्यक ठेवा", value=True)

    bg_col1, bg_col2 = st.columns([2, 1])
    with bg_col1:
        bg_auto_920_945 = st.checkbox("📲 9:20 ते 9:45 AM दरम्यान दर 5 मिनिटांनी Telegram + Mobile Notification अलर्ट पाठवा", value=True)
    with bg_col2:
        run_bg_now = st.button("🔔 आताच बॅकग्राउंड अलर्ट चेक करा")

    @st.fragment(run_every=300 if bg_auto_920_945 else None)
    def background_alert_watcher():
        now_ist = datetime.now(IST)
        in_window = (now_ist.weekday() < 5) and (dt_time(9, 20) <= now_ist.time() <= dt_time(9, 46))
        cur_st = load_store()
        if run_bg_now or (bg_auto_920_945 and in_window):
            cnt, status_msg = run_background_alert_cycle(
                stock_universe=stock_list,
                cid=cur_st.get("client_id", "").strip(),
                token=cur_st.get("access_token", "").strip(),
                tg_token=cur_st.get("telegram_bot_token", "").strip(),
                tg_chat_id=cur_st.get("telegram_chat_id", "").strip(),
                ntfy_topic=cur_st.get("ntfy_topic", "").strip(),
                min_vol_mult=min_vol_mult,
                enable_1d_5m_confirm=enable_1d_5m_confirm,
                enable_pre_momentum=enable_pre_momentum,
                pre_vol_mult=pre_vol_mult,
                pre_squeeze_pct=pre_squeeze_pct,
                pre_near_pct=pre_near_pct,
                pre_min_rsi=pre_min_rsi,
                require_vwap_ema=require_vwap_ema,
                require_orb_or_pdhl_vol=require_orb_or_pdhl_vol,
            )
            if cnt > 0:
                st.success(f"📲 {cnt} नवीन अलर्ट Telegram व मोबाईल नोटिफिकेशनवर पाठवले आहेत!")
            elif run_bg_now:
                st.caption(f"बॅकग्राउंड अलर्ट तपासणी पूर्ण ({status_msg}). नवीन अलर्ट नाहीत.")

        st_data = load_alert_state()
        if st_data.get("alerts"):
            with st.expander("📋 आज पाठवलेले बॅकग्राउंड अलर्ट्स (Telegram & Mobile)", expanded=False):
                st.dataframe(pd.DataFrame(st_data["alerts"]), use_container_width=True, hide_index=True)

    background_alert_watcher()

    if st.button("🚀 Candlestick स्कॅन सुरू करा"):
        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not active_token or not active_cid:
            st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
        else:
            fyers = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
            pre_mom_list = []
            matches = []
            bullish_15_to_5 = []
            bearish_15_to_5 = []
            progress = st.progress(0)
            status_text = st.empty()
            is_full_day = scan_mode.startswith("संपूर्ण")

            for idx, (fyers_symbol, short_name, sector) in enumerate(stock_list):
                status_text.text(f"स्कॅनिंग: {short_name} ({idx + 1}/{len(stock_list)})")
                try:
                    df_d = get_candles(fyers, fyers_symbol, "D", 45)
                    df_5m = get_candles(fyers, fyers_symbol, "5", 7)
                    df_15m = get_candles(fyers, fyers_symbol, "15", 7)

                    tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"

                    if enable_pre_momentum and not df_5m.empty:
                        p_hit = detect_pre_momentum_5m(
                            df_5m=df_5m,
                            df_daily=df_d,
                            vol_mult=pre_vol_mult,
                            squeeze_pct=pre_squeeze_pct,
                            near_level_pct=pre_near_pct,
                            min_rsi_5m=pre_min_rsi,
                            require_vwap_ema=require_vwap_ema,
                            require_orb_or_pdhl_vol=require_orb_or_pdhl_vol,
                        )
                        if p_hit:
                            p_is_bull = p_hit["Signal"].startswith("🟢")
                            allow_p = (
                                bias_filter == "दोन्ही (Bullish & Bearish)"
                                or (bias_filter == "फक्त Bullish" and p_is_bull)
                                or (bias_filter == "फक्त Bearish" and not p_is_bull)
                            )
                            if allow_p:
                                pre_mom_list.append({
                                    "Signal": p_hit["Signal"],
                                    "Stock": short_name,
                                    "Sector": sector,
                                    "Time": p_hit["Time"],
                                    "LTP": p_hit["LTP"],
                                    "VWAP": p_hit["VWAP"],
                                    "5m_Vol_x": p_hit["5m_Vol_x"],
                                    "Range_%": p_hit["Range_%"],
                                    "RSI_5m": p_hit["RSI_5m"],
                                    "Setup": p_hit["Setup"],
                                    "Chart": tv_url,
                                })

                    if enable_1d_5m_confirm and not df_d.empty and not df_5m.empty:
                        bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=min_vol_mult)
                        if bias:
                            is_bull = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bullish") and bias == "Bullish"
                            is_bear = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bearish") and bias == "Bearish"
                            if is_bull or is_bear:
                                sig_label = "🟢 Bullish" if bias == "Bullish" else "🔴 Bearish"

                                confirmed, trig_time = check_5min_confirmation(df_5m, bias, full_day=is_full_day)
                                if confirmed:
                                    matches.append({
                                        "Signal": sig_label,
                                        "Stock": short_name,
                                        "Sector": sector,
                                        "1D_Pattern": pattern_name,
                                        "5m_Confirm_Time": trig_time,
                                        "LTP": round(df_5m["close"].iloc[-1], 2),
                                        "1D_Vol": f"{rel_vol}x",
                                        "Chart": tv_url
                                    })

                                op_ok, op_info = check_first_15m_to_next_5m(df_15m, df_5m, bias)
                                if op_ok:
                                    row_item = {
                                        "Stock": short_name,
                                        "Sector": sector,
                                        "1D_Pattern": pattern_name,
                                        "15m_to_5m_Close": op_info,
                                        "LTP": round(df_5m["close"].iloc[-1], 2),
                                        "1D_Vol": f"{rel_vol}x",
                                        "Chart": tv_url
                                    }
                                    if bias == "Bullish":
                                        bullish_15_to_5.append(row_item)
                                    else:
                                        bearish_15_to_5.append(row_item)
                    time.sleep(0.15)
                except Exception:
                    pass
                progress.progress((idx + 1) / len(stock_list))

            status_text.text("स्कॅनिंग पूर्ण झाले.")

            if enable_pre_momentum:
                st.subheader("⚡ मोठी मूव्ह होण्याआधीचे Pre-Momentum स्टॉक्स (VWAP/EMA + Squeeze + PDH/PDL/ORB Vol)")
                if pre_mom_list:
                    st.success(f"🔥 संभाव्य मोमेंटमपूर्वीचे {len(pre_mom_list)} स्टॉक्स सापडले!")
                    st.dataframe(
                        pd.DataFrame(pre_mom_list),
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("सध्याच्या Pre-Momentum निकषांनुसार कोणताही स्टॉक आढळला नाही.")
                st.divider()

            if enable_1d_5m_confirm:
                st.subheader("⏱️ इंट्रा-डे: पहिल्या 15m कॅन्डल क्लोज नंतर पुढच्या 5m कॅन्डल क्लोज झालेले स्टॉक्स")
                col_b, col_s = st.columns(2)

                with col_b:
                    st.markdown("### 🟢 Bullish स्टॉक्सची यादी")
                    if bullish_15_to_5:
                        st.success(f"एकूण {len(bullish_15_to_5)} Bullish स्टॉक्स")
                        st.dataframe(
                            pd.DataFrame(bullish_15_to_5),
                            column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                            use_container_width=True,
                            hide_index=True
                        )
                    else:
                        st.info("सध्या कोणताही Bullish स्टॉक आढळला नाही.")

                with col_s:
                    st.markdown("### 🔴 Bearish स्टॉक्सची यादी")
                    if bearish_15_to_5:
                        st.error(f"एकूण {len(bearish_15_to_5)} Bearish स्टॉक्स")
                        st.dataframe(
                            pd.DataFrame(bearish_15_to_5),
                            column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                            use_container_width=True,
                            hide_index=True
                        )
                    else:
                        st.info("सध्या कोणताही Bearish स्टॉक आढळला नाही.")

                st.divider()
                st.subheader("🕯️ 1D Candlestick + 5m फॉलो-अप कन्फर्मेशन स्टॉक्स")
                if matches:
                    st.success(f"🎉 एकूण {len(matches)} स्टॉक्समध्ये पॅटर्न + 5m कन्फर्मेशन सापडले!")
                    st.dataframe(
                        pd.DataFrame(matches),
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("सध्या दिलेल्या निकषानुसार कोणताही स्टॉक सापडला नाही. किमान व्हॉल्यूम थोडा कमी करून तपासा.")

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

    n500_csv = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
    n500_list = load_stock_universe(n500_csv)
    st.caption(f"Loaded Nifty 500 Stocks: {len(n500_list)} ({n500_csv})")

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

with tab_news:
    st.subheader("📰 Monday to Sunday Stock Market News Updates (English)")
    st.markdown("या टॅबमध्ये **सोमवार ते रविवार (संपूर्ण ७ दिवसांच्या)** स्टॉक मार्केट आणि F&O स्टॉक्सच्या ताज्या बातम्या English मध्ये तपासल्या जातात.")

    col_n1, col_n2 = st.columns([2, 1])
    with col_n1:
        news_limit = st.slider("किती F&O स्टॉक्सच्या सोमवार ते रविवार बातम्या तपासायच्या?", 20, len(stock_list), min(60, len(stock_list)), 10)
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

        target_stocks = stock_list[:news_limit]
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
