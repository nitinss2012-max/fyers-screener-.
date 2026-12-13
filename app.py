import json
import os
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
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
    "record", "growth", "rises", "gains", "stake buy", "relief", "clearance", "rally", "boom"
]

BEARISH_WORDS = [
    "loss", "fall", "falls", "drop", "plunge", "penalty", "fine", "raid", "sebi", "notice",
    "downgrade", "cut", "sell rating", "fraud", "default", "resign", "resignation",
    "probe", "investigation", "recall", "warning", "weak", "slump", "decline", "fire",
    "ban", "suspend", "dispute", "tax demand", "show cause", "crash", "war", "recession", "tariff"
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
    }
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                for k in ["client_id", "secret_key", "redirect_uri", "access_token", "token_date", "telegram_bot_token", "telegram_chat_id"]:
                    if saved.get(k):
                        data[k] = saved[k]
        except Exception:
            pass
    return data


def save_store(client_id, secret_key, redirect_uri, access_token, token_date, telegram_bot_token="", telegram_chat_id=""):
    existing = load_store()
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "client_id": client_id.strip(),
            "secret_key": secret_key.strip(),
            "redirect_uri": redirect_uri.strip(),
            "access_token": access_token.strip(),
            "token_date": token_date,
            "telegram_bot_token": (telegram_bot_token if telegram_bot_token is not None else existing.get("telegram_bot_token", "")).strip(),
            "telegram_chat_id": (telegram_chat_id if telegram_chat_id is not None else existing.get("telegram_chat_id", "")).strip(),
        }, f)


def send_telegram_alert(message_text, bot_token="", chat_id=""):
    """
    Telegram वर अलर्ट पाठवण्यासाठी फंक्शन.
    HTML/Markdown त्रुटी टाळण्यासाठी सुरक्षित पद्धतीने मेसेज पाठवते.
    """
    if not bot_token or not chat_id:
        st.warning("⚠️ Telegram Bot Token किंवा Chat ID सेट केलेला नाही. वर Settings मध्ये सेव्ह करा.")
        return False
    try:
        url = f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage"
        # Telegram message limit is 4096 chars
        chunks = [message_text[i:i + 3900] for i in range(0, len(message_text), 3900)]
        all_ok = True
        for chunk in chunks:
            payload = {
                "chat_id": chat_id.strip(),
                "text": chunk,
                "disable_web_page_preview": True
            }
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code != 200:
                all_ok = False
                st.error(f"Telegram API त्रुटी: {resp.text}")
        return all_ok
    except Exception as e:
        st.error(f"Telegram अलर्ट पाठवताना एरर: {e}")
        return False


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


def build_readable_links(clean_title, source_name, rss_link):
    search_q = urllib.parse.quote(f"{clean_title} {source_name}")
    english_article_url = f"https://www.google.com/search?q={search_q}&tbm=nws"
    if rss_link and "news.google.com" not in rss_link:
        english_article_url = rss_link
    marathi_news_url = f"https://news.google.com/search?q={urllib.parse.quote(clean_title)}&hl=mr&gl=IN&ceid=IN:mr"
    return english_article_url, marathi_news_url


@st.cache_data(ttl=1800)
def fetch_stock_news(symbol_name, weekend_only=False):
    try:
        query = urllib.parse.quote(f"{symbol_name} stock news -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            items = root.findall(".//item")[:10]
            now_ist = datetime.now(IST)
            days_since_sat = (now_ist.weekday() - 5) % 7
            sat_start = (now_ist - timedelta(days=days_since_sat)).replace(hour=0, minute=0, second=0, microsecond=0)
            sun_end = sat_start + timedelta(days=2)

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

                sentiment_label, _ = classify_headline_sentiment(raw_title)
                eng_link, mar_link = build_readable_links(raw_title, source_name, rss_link)

                if weekend_only and pub_raw:
                    try:
                        dt_pub = parsedate_to_datetime(pub_raw).astimezone(IST)
                        if not (sat_start <= dt_pub <= sun_end):
                            continue
                    except Exception:
                        pass

                news_list.append({
                    "title": raw_title,
                    "source": source_name,
                    "link": rss_link,
                    "published": pub_raw,
                    "sentiment": sentiment_label,
                    "eng_link": eng_link,
                    "mar_link": mar_link,
                    "check": combined_check,
                })
            return news_list
        return []
    except Exception:
        return []


@st.cache_data(ttl=900)
def fetch_general_market_news(category="National"):
    """
    डेली नॅशनल आणि इंटरनॅशनल मार्केट/बिझनेस/पॉलिसी बातम्या आणण्यासाठी.
    """
    queries_map = {
        "National (India Market & Economy)": "India stock market Nifty Sensex RBI economy news",
        "International (Global Market, US Fed, Geopolitics)": "US stock market Fed global economy crude oil geopolitics news",
        "Sector & Corporate Breaking News": "Indian corporate earnings merger SEBI order wins news",
    }
    search_term = queries_map.get(category, "India stock market news")
    try:
        query = urllib.parse.quote(f"{search_term} -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=8)
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.content)
        items = root.findall(".//item")[:15]
        news_list = []
        for item in items:
            raw_title = item.find("title").text if item.find("title") is not None else ""
            rss_link = item.find("link").text if item.find("link") is not None else ""
            pub_raw = item.find("pubDate").text if item.find("pubDate") is not None else ""
            source_el = item.find("source")
            source_name = source_el.text.strip() if (source_el is not None and source_el.text) else "News"

            if not raw_title:
                continue
            combined_check = f"{raw_title} {source_name} {rss_link}".lower()
            if any(b in combined_check for b in BLOCKED_SOURCES):
                continue

            sentiment_label, _ = classify_headline_sentiment(raw_title)
            eng_link, mar_link = build_readable_links(raw_title, source_name, rss_link)

            pub_ist_str = pub_raw
            if pub_raw:
                try:
                    dt_pub = parsedate_to_datetime(pub_raw).astimezone(IST)
                    pub_ist_str = dt_pub.strftime("%d-%b-%Y %I:%M %p IST")
                except Exception:
                    pass

            news_list.append({
                "Category": category.split(" ")[0],
                "Sentiment": sentiment_label,
                "Headline": raw_title,
                "Source": source_name,
                "Published_IST": pub_ist_str,
                "English_News": eng_link,
                "Marathi_News": mar_link,
            })
        return news_list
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


def fetch_fyers_history_df(fyers, symbol, resolution="D", days_back=240):
    return get_candles(fyers, symbol, resolution, days_back)


def analyze_index_oi(fyers, index_name, fyers_symbol, strike_count=10):
    """
    Nifty, BankNifty, Sensex यांच्या Option Chain मधील Change in Open Interest (oich) चे विश्लेषण करून
    इंट्राडे Bullish / Bearish अंदाज काढतो.
    """
    try:
        res = fyers.optionchain(data={"symbol": fyers_symbol, "strikecount": strike_count, "timestamp": ""})
        if res.get("s") != "ok" or "data" not in res:
            return {"Index": index_name, "Error": f"API प्रतिसाद त्रुटी: {res.get('message', res)}"}

        oc_data = res["data"]
        options_chain = oc_data.get("optionsChain", [])
        if not options_chain:
            return {"Index": index_name, "Error": "Option Chain डेटा रिकामा आहे."}

        spot_price = 0.0
        total_ce_oi = 0
        total_pe_oi = 0
        total_ce_oich = 0
        total_pe_oich = 0
        strike_rows = []

        for item in options_chain:
            opt_type = item.get("option_type", "")
            strike = item.get("strike_price", 0)
            ltp = float(item.get("ltp", 0) or 0)
            oi = int(item.get("oi", 0) or 0)
            oich = int(item.get("oich", 0) or 0)

            if opt_type == "" and strike == -1:
                spot_price = ltp
                continue

            if opt_type == "CE":
                total_ce_oi += oi
                total_ce_oich += oich
            elif opt_type == "PE":
                total_pe_oi += oi
                total_pe_oich += oich

            if strike and strike > 0:
                strike_rows.append({
                    "Strike": strike,
                    "Type": opt_type,
                    "LTP": round(ltp, 2),
                    "OI": oi,
                    "Chg_in_OI": oich
                })

        if spot_price == 0.0 and "indiavixData" in oc_data:
            spot_price = float(oc_data.get("indiavixData", {}).get("ltp", 0) or 0)

        net_pe_minus_ce_oich = total_pe_oich - total_ce_oich
        oi_pcr = round(total_pe_oi / total_ce_oi, 2) if total_ce_oi > 0 else 0.0

        if total_pe_oich > total_ce_oich and net_pe_minus_ce_oich > 0:
            if total_ce_oich < 0:
                signal = "🟢 Strong Bullish (Put Writing + Call Unwinding)"
            else:
                signal = "🟢 Bullish (Put Writing जास्त)"
        elif total_ce_oich > total_pe_oich and net_pe_minus_ce_oich < 0:
            if total_pe_oich < 0:
                signal = "🔴 Strong Bearish (Call Writing + Put Unwinding)"
            else:
                signal = "🔴 Bearish (Call Writing जास्त)"
        else:
            signal = "🟡 Sideways / Rangebound"

        df_strikes = pd.DataFrame(strike_rows)
        pivoted_df = pd.DataFrame()
        if not df_strikes.empty:
            ce_df = df_strikes[df_strikes["Type"] == "CE"][["Strike", "LTP", "OI", "Chg_in_OI"]].rename(
                columns={"LTP": "CE_LTP", "OI": "CE_OI", "Chg_in_OI": "CE_Chg_OI"}
            )
            pe_df = df_strikes[df_strikes["Type"] == "PE"][["Strike", "LTP", "OI", "Chg_in_OI"]].rename(
                columns={"LTP": "PE_LTP", "OI": "PE_OI", "Chg_in_OI": "PE_Chg_OI"}
            )
            pivoted_df = pd.merge(ce_df, pe_df, on="Strike", how="outer").sort_values("Strike").reset_index(drop=True)

        return {
            "Index": index_name,
            "Spot": round(spot_price, 2),
            "Signal": signal,
            "CE_Chg_OI": total_ce_oich,
            "PE_Chg_OI": total_pe_oich,
            "Net_OI_Diff (PE-CE)": net_pe_minus_ce_oich,
            "Total_CE_OI": total_ce_oi,
            "Total_PE_OI": total_pe_oi,
            "PCR": oi_pcr,
            "Strike_Table": pivoted_df,
            "Error": None
        }
    except Exception as e:
        return {"Index": index_name, "Error": str(e)}


def get_prev_and_today_ohlcv(df):
    """
    कालच्या पूर्ण बंद कॅन्डलचे Open, High, Low, Close, Volume आणि आजच्या कॅन्डलचे Volume व गुणोत्तर काढतो.
    """
    if df is None or len(df) < 2:
        return {}
    prev_c = df.iloc[-2]
    curr_c = df.iloc[-1]

    prev_o = round(float(prev_c["open"]), 2)
    prev_h = round(float(prev_c["high"]), 2)
    prev_l = round(float(prev_c["low"]), 2)
    prev_cl = round(float(prev_c["close"]), 2)
    prev_v = int(prev_c["volume"])
    curr_v = int(curr_c["volume"])
    vol_vs_prev = round(curr_v / prev_v, 2) if prev_v > 0 else 0.0

    return {
        "Prev_Open": prev_o,
        "Prev_High": prev_h,
        "Prev_Low": prev_l,
        "Prev_Close": prev_cl,
        "Prev_Vol": prev_v,
        "Today_Vol": curr_v,
        "Vol_vs_PrevDay": f"{vol_vs_prev}x",
        "vol_vs_prev_num": vol_vs_prev
    }


def evaluate_nifty500_stock(
    symbol,
    df,
    min_price=50.0,
    max_price=50000.0,
    min_vol_ratio=1.5,
    min_prev_vol_ratio=0.5,
    min_turnover=5_00_00_000,
    retest_tolerance=0.015,
):
    if df is None or df.empty or len(df) < 30:
        return None

    last = df.iloc[-1]
    close_p = float(last["close"])
    vol_last = float(last["volume"])
    turnover = close_p * vol_last

    if not (min_price <= close_p <= max_price):
        return None
    if turnover < min_turnover:
        return None

    ohlcv_info = get_prev_and_today_ohlcv(df)
    if not ohlcv_info:
        return None

    if ohlcv_info["vol_vs_prev_num"] < min_prev_vol_ratio:
        return None

    avg_vol = float(df["volume"].iloc[-21:-1].mean())
    vol_ratio = round(vol_last / avg_vol, 2) if avg_vol > 0 else 0.0
    if vol_ratio < min_vol_ratio:
        return None

    lookback = df.iloc[-127:-1] if len(df) >= 127 else df.iloc[:-1]
    six_m_high = float(lookback["high"].max()) if not lookback.empty else close_p

    broke_high = close_p >= six_m_high * (1.0 - retest_tolerance)
    near_retest = abs(close_p - six_m_high) / six_m_high <= retest_tolerance if six_m_high > 0 else False
    if not (broke_high or near_retest):
        return None

    short_sym = symbol.replace("NSE:", "").replace("-EQ", "")
    news_items = fetch_stock_news(short_sym, weekend_only=False)
    news_sentiment = news_items[0]["sentiment"] if news_items else "⚪ Neutral"

    return {
        "Close": round(close_p, 2),
        "6M_High": round(six_m_high, 2),
        "Prev_Open": ohlcv_info["Prev_Open"],
        "Prev_High": ohlcv_info["Prev_High"],
        "Prev_Low": ohlcv_info["Prev_Low"],
        "Prev_Close": ohlcv_info["Prev_Close"],
        "Prev_Vol": ohlcv_info["Prev_Vol"],
        "Today_Vol": ohlcv_info["Today_Vol"],
        "Vol_vs_PrevDay": ohlcv_info["Vol_vs_PrevDay"],
        "Vol_20D_Avg_x": vol_ratio,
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


store = load_store()
today_str = datetime.now(IST).strftime("%Y-%m-%d")
is_today_valid = bool(store["access_token"]) and (store["token_date"] == today_str)

if is_today_valid:
    st.success(f"✅ आजचा ({today_str}) Access Token सक्रिय आहे!")
else:
    st.warning("⚠️ आजचा Access Token तयार नाही. खालील १-क्लिक लॉगिन लिंकवरून टोकन जनरेट करा:")

with st.expander("🔑 Fyers Daily Auto-Login & Telegram Alert Settings", expanded=not is_today_valid):
    col_api1, col_api2 = st.columns(2)
    with col_api1:
        st.markdown("#### Fyers API Settings")
        client_id = st.text_input("Fyers App ID (Client ID)", value=store["client_id"], type="password")
        secret_key = st.text_input("Fyers Secret Key", value=store["secret_key"], type="password")
        redirect_uri = st.text_input("Redirect URI", value=store["redirect_uri"] or DEFAULT_REDIRECT_URI)

    with col_api2:
        st.markdown("#### 📲 Telegram Auto-Alert Settings")
        tg_bot_token = st.text_input("Telegram Bot Token", value=store.get("telegram_bot_token", ""), type="password")
        tg_chat_id = st.text_input("Telegram Chat ID (उदा. 123456789 किंवा -100...)", value=store.get("telegram_chat_id", ""))
        auto_tg_send = st.checkbox("स्कॅन पूर्ण होताच ऑटोमॅटिक Telegram अलर्ट पाठवा", value=True)

    c_save, c_test = st.columns(2)
    with c_save:
        if st.button("💾 Fyers व Telegram माहिती सेव्ह करा"):
            save_store(
                client_id, secret_key, redirect_uri,
                store["access_token"], store["token_date"],
                tg_bot_token, tg_chat_id
            )
            st.success("API व Telegram माहिती सेव्ह झाली!")
            st.rerun()
    with c_test:
        if st.button("📨 Telegram टेस्ट मेसेज पाठवा"):
            now_ist_lbl = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
            ok = send_telegram_alert(
                f"✅ Bharat Market Bot कनेक्ट झाले आहे!\nवेळ: {now_ist_lbl}",
                bot_token=tg_bot_token,
                chat_id=tg_chat_id
            )
            if ok:
                st.success("🎉 Telegram वर टेस्ट मेसेज यशस्वीरित्या गेला!")

    st.divider()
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
                            client_id, secret_key, redirect_uri,
                            new_token, today_str,
                            tg_bot_token, tg_chat_id
                        )
                        st.success("🎉 Access Token यशस्वीरित्या तयार होऊन सेव्ह झाला आहे!")
                        st.rerun()
                    else:
                        st.error(f"टोकन मिळाला नाही. Fyers प्रतिसाद: {res}")
        except Exception as e:
            st.error(f"लॉगिन लिंक तयार करताना एरर: {e}")
    else:
        st.info("लॉगिन लिंक दिसण्यासाठी वर तुमचा Client ID आणि Secret Key टाका.")


stock_list = load_stock_universe("fno_stocks.csv")
st.caption(f"एकूण F&O स्टॉक्स: {len(stock_list)}")

# टॅब क्रम: 1) Index OI, 2) 1D Candlestick + 5m, 3) Nifty 500 Screener, 4) News (सगळ्यात शेवटी)
tab_oi, tab_candle, tab_n500, tab_news = st.tabs([
    "📊 1. Index OI Intraday (Nifty/BNF/Sensex)",
    "🕯️ 2. 1D Candlestick + 5m Confirmation",
    "🎯 3. Nifty 500 Exact Screener",
    "📰 4. Daily National, International & Weekend News",
])

# ==========================================
# TAB 1: NIFTY, BANKNIFTY, SENSEX CHANGE IN OI
# ==========================================
with tab_oi:
    st.subheader("📊 Nifty, BankNifty आणि Sensex — Change in Open Interest (OI) Intraday दिशा")
    st.markdown(
        "**संकल्पना:** Option Chain मध्ये **Put Change in OI (PE Writing)** जास्त असल्यास सपोर्ट मजबूत होऊन मार्केट **🟢 Bullish** राहण्याची शक्यता असते, "
        "तर **Call Change in OI (CE Writing)** जास्त असल्यास रेझिस्टन्स मजबूत होऊन मार्केट **🔴 Bearish** राहण्याची शक्यता असते."
    )

    strike_range = st.slider("ATM च्या वर-खाली किती Strikes तपासायचे?", min_value=5, max_value=20, value=10, step=1)

    if st.button("🔄 Index Change in OI तपासा (Nifty / BankNifty / Sensex)", type="primary"):
        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not active_token or not active_cid:
            st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
        else:
            fyers_oi = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
            indices_to_check = [
                ("NIFTY 50", "NSE:NIFTY50-INDEX"),
                ("BANKNIFTY", "NSE:NIFTYBANK-INDEX"),
                ("SENSEX", "BSE:SENSEX-INDEX"),
            ]

            summary_rows = []
            detailed_results = []

            with st.spinner("Nifty, BankNifty आणि Sensex चा Option Chain डेटा तपासत आहे..."):
                for idx_name, idx_sym in indices_to_check:
                    res_oi = analyze_index_oi(fyers_oi, idx_name, idx_sym, strike_count=strike_range)
                    detailed_results.append(res_oi)
                    if not res_oi.get("Error"):
                        summary_rows.append({
                            "Index": res_oi["Index"],
                            "Spot": res_oi["Spot"],
                            "Intraday_Outlook": res_oi["Signal"],
                            "Call_Chg_OI (CE)": f"{res_oi['CE_Chg_OI']:,}",
                            "Put_Chg_OI (PE)": f"{res_oi['PE_Chg_OI']:,}",
                            "Net_Diff (PE - CE)": f"{res_oi['Net_OI_Diff (PE-CE)']:,}",
                            "OI_PCR": res_oi["PCR"],
                        })
                    time.sleep(0.25)

            if summary_rows:
                st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

                if auto_tg_send:
                    now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                    tg_lines = [f"📊 INDEX CHANGE IN OI ALERT ({now_str} IST)\n"]
                    for r in summary_rows:
                        tg_lines.append(
                            f"• {r['Index']} (Spot: {r['Spot']})\n"
                            f"  दिशा: {r['Intraday_Outlook']}\n"
                            f"  CE Chg OI: {r['Call_Chg_OI (CE)']} | PE Chg OI: {r['Put_Chg_OI (PE)']}\n"
                            f"  Net (PE-CE): {r['Net_Diff (PE - CE)']} | PCR: {r['OI_PCR']}\n"
                        )
                    if send_telegram_alert("\n".join(tg_lines), tg_bot_token, tg_chat_id):
                        st.toast("📲 Index OI अलर्ट Telegram वर पाठवला!")

            cols_idx = st.columns(3)
            for col_box, item in zip(cols_idx, detailed_results):
                with col_box:
                    st.markdown(f"### {item['Index']}")
                    if item.get("Error"):
                        st.error(item["Error"])
                    else:
                        st.metric(label="Spot LTP", value=item["Spot"])
                        if "Bullish" in item["Signal"]:
                            st.success(item["Signal"])
                        elif "Bearish" in item["Signal"]:
                            st.error(item["Signal"])
                        else:
                            st.warning(item["Signal"])

                        st.write(f"**Call Chg in OI:** `{item['CE_Chg_OI']:,}`")
                        st.write(f"**Put Chg in OI:** `{item['PE_Chg_OI']:,}`")
                        st.write(f"**Net Diff (PE - CE):** `{item['Net_OI_Diff (PE-CE)']:,}`")
                        st.write(f"**Total OI PCR:** `{item['PCR']}`")

            st.divider()
            st.subheader("📋 Strike-wise Change in OI तपशील")
            for item in detailed_results:
                if not item.get("Error") and not item["Strike_Table"].empty:
                    with st.expander(f"{item['Index']} — Strike-wise CE/PE Change in OI पहा", expanded=False):
                        st.dataframe(item["Strike_Table"], use_container_width=True, hide_index=True)

# ==========================================
# TAB 2: 1D CANDLESTICK + 5m (PREV OHLCV + TODAY VOL)
# ==========================================
with tab_candle:
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        min_vol_mult = st.slider("1D किमान व्हॉल्यूम (20D सरासरीच्या पट)", 1.0, 3.0, 1.3, 0.1)
    with col2:
        min_prev_vol_mult_t1 = st.slider("आजचा Vol / कालचा Vol (किमान पट)", 0.2, 3.0, 0.8, 0.1)
    with col3:
        bias_filter = st.selectbox("दिशा निवडा (Direction)", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])
    with col4:
        scan_mode = st.selectbox("5m कन्फर्मेशन मोड", ["संपूर्ण दिवसभर (Full Last Session)", "फक्त शेवटच्या १० मिनिटांत (Live)"])

    if st.button("🚀 Candlestick स्कॅन सुरू करा"):
        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not active_token or not active_cid:
            st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
        else:
            fyers = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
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

                    if not df_d.empty and not df_5m.empty:
                        ohlcv_d = get_prev_and_today_ohlcv(df_d)
                        if not ohlcv_d or ohlcv_d["vol_vs_prev_num"] < min_prev_vol_mult_t1:
                            progress.progress((idx + 1) / len(stock_list))
                            continue

                        bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=min_vol_mult)
                        if bias:
                            is_bull = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bullish") and bias == "Bullish"
                            is_bear = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bearish") and bias == "Bearish"
                            if is_bull or is_bear:
                                sig_label = "🟢 Bullish" if bias == "Bullish" else "🔴 Bearish"
                                tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"

                                confirmed, trig_time = check_5min_confirmation(df_5m, bias, full_day=is_full_day)
                                if confirmed:
                                    matches.append({
                                        "Signal": sig_label,
                                        "Stock": short_name,
                                        "Sector": sector,
                                        "1D_Pattern": pattern_name,
                                        "5m_Confirm_Time": trig_time,
                                        "LTP": round(df_5m["close"].iloc[-1], 2),
                                        "Prev_Open": ohlcv_d["Prev_Open"],
                                        "Prev_High": ohlcv_d["Prev_High"],
                                        "Prev_Low": ohlcv_d["Prev_Low"],
                                        "Prev_Close": ohlcv_d["Prev_Close"],
                                        "Prev_Vol": ohlcv_d["Prev_Vol"],
                                        "Today_Vol": ohlcv_d["Today_Vol"],
                                        "Vol_vs_PrevDay": ohlcv_d["Vol_vs_PrevDay"],
                                        "1D_Vol_20D": f"{rel_vol}x",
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
                                        "Prev_Open": ohlcv_d["Prev_Open"],
                                        "Prev_High": ohlcv_d["Prev_High"],
                                        "Prev_Low": ohlcv_d["Prev_Low"],
                                        "Prev_Close": ohlcv_d["Prev_Close"],
                                        "Prev_Vol": ohlcv_d["Prev_Vol"],
                                        "Today_Vol": ohlcv_d["Today_Vol"],
                                        "Vol_vs_PrevDay": ohlcv_d["Vol_vs_PrevDay"],
                                        "1D_Vol_20D": f"{rel_vol}x",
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

            if auto_tg_send and (matches or bullish_15_to_5 or bearish_15_to_5):
                now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                tg_msg = [f"🕯️ F&O CANDLESTICK + VOLUME ALERT ({now_str} IST)\n"]
                if matches:
                    tg_msg.append(f"📌 1D Pattern + 5m Confirm ({len(matches)} स्टॉक्स):")
                    for m in matches[:15]:
                        tg_msg.append(
                            f"• {m['Signal']} {m['Stock']} | LTP: {m['LTP']} | {m['1D_Pattern']} | "
                            f"Vol vs Prev: {m['Vol_vs_PrevDay']} | Prev H/L: {m['Prev_High']}/{m['Prev_Low']}"
                        )
                if bullish_15_to_5:
                    tg_msg.append(f"\n🟢 15m->5m Bullish ({len(bullish_15_to_5)}): " + ", ".join([x["Stock"] for x in bullish_15_to_5[:15]]))
                if bearish_15_to_5:
                    tg_msg.append(f"\n🔴 15m->5m Bearish ({len(bearish_15_to_5)}): " + ", ".join([x["Stock"] for x in bearish_15_to_5[:15]]))

                if send_telegram_alert("\n".join(tg_msg), tg_bot_token, tg_chat_id):
                    st.toast("📲 F&O Candlestick अलर्ट Telegram वर पाठवला!")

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

# ==========================================
# TAB 3: NIFTY 500 SCREENER (PREV OHLCV + TODAY VOL)
# ==========================================
with tab_n500:
    st.subheader("🎯 Nifty 500 Exact Stock Screener")

    with st.expander("⚙️ Screener Parameters", expanded=True):
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            min_price = st.number_input("Min Price (₹)", min_value=1.0, value=50.0, step=10.0, key="n500_min_p")
            max_price = st.number_input("Max Price (₹)", min_value=10.0, value=50000.0, step=500.0, key="n500_max_p")
        with c2:
            min_vol_ratio = st.slider("Min Volume Spike (x 20D Avg)", 1.0, 5.0, 1.5, 0.1, key="n500_vol")
            min_prev_vol_ratio = st.slider("आजचा Vol / कालचा Vol (किमान पट)", 0.2, 5.0, 0.8, 0.1, key="n500_prev_vol")
        with c3:
            retest_tol_pct = st.slider("Retest Tolerance (%)", 0.5, 5.0, 1.5, 0.25, key="n500_ret")
            min_turnover_cr = st.number_input("Min Turnover (₹ Cr)", min_value=0.1, value=5.0, step=1.0, key="n500_turn")
        with c4:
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
                    df_sym = fetch_fyers_history_df(fyers_client, sym, resolution="D", days_back=240)
                    if df_sym is None or df_sym.empty:
                        continue
                    row = evaluate_nifty500_stock(
                        symbol=sym,
                        df=df_sym,
                        min_price=min_price,
                        max_price=max_price,
                        min_vol_ratio=min_vol_ratio,
                        min_prev_vol_ratio=min_prev_vol_ratio,
                        min_turnover=min_turnover_cr * 1_00_00_000,
                        retest_tolerance=retest_tol_pct / 100.0,
                    )
                    if row:
                        if exclude_bearish and str(row.get("News Sentiment", "")).startswith("Bearish"):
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
                    "Stock", "Close", "6M_High", "Prev_Open", "Prev_High", "Prev_Low", "Prev_Close",
                    "Prev_Vol", "Today_Vol", "Vol_vs_PrevDay", "Vol_20D_Avg_x", "Turnover_Cr",
                    "News Sentiment", "Chart"
                ]
                df_res = df_res[[c for c in cols_order if c in df_res.columns]]
                st.success(f"अटी पूर्ण करणारे {len(df_res)} स्टॉक्स सापडले.")
                st.dataframe(
                    df_res,
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True
                )

                if auto_tg_send:
                    now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                    tg_n500 = [f"🎯 NIFTY 500 SCREENER ALERT ({now_str} IST)\nएकूण {len(df_res)} स्टॉक्स:\n"]
                    for _, r in df_res.head(20).iterrows():
                        tg_n500.append(
                            f"• {r['Stock']} | Close: ₹{r['Close']} (6M High: ₹{r['6M_High']}) | "
                            f"Vol vs Prev: {r['Vol_vs_PrevDay']} | 20D Vol: {r['Vol_20D_Avg_x']}x | {r['News Sentiment']}"
                        )
                    if send_telegram_alert("\n".join(tg_n500), tg_bot_token, tg_chat_id):
                        st.toast("📲 Nifty 500 अलर्ट Telegram वर पाठवला!")
            else:
                st.info("सध्याच्या पॅरामीटर्सनुसार कोणताही स्टॉक जुळला नाही.")

# ==========================================
# TAB 4 (सगळ्यात शेवटी): DAILY NATIONAL, INTERNATIONAL & WEEKEND NEWS
# ==========================================
with tab_news:
    st.subheader("📰 डेली नॅशनल, इंटरनॅशनल आणि स्टॉक न्यूज अपडेट्स")

    news_sub1, news_sub2 = st.tabs([
        "🌐 डेली National व International मार्केट न्यूज",
        "📅 शनिवार-रविवार F&O स्टॉक न्यूज (सोमवारचा अंदाज)"
    ])

    with news_sub1:
        st.markdown("दररोजच्या **भारतीय (National)** आणि **जागतिक (International - US Fed, Crude, Geopolitics)** बातम्यांचे लाईव्ह अपडेट्स:")
        selected_cats = st.multiselect(
            "बातम्यांचे प्रकार निवडा:",
            [
                "National (India Market & Economy)",
                "International (Global Market, US Fed, Geopolitics)",
                "Sector & Corporate Breaking News"
            ],
            default=[
                "National (India Market & Economy)",
                "International (Global Market, US Fed, Geopolitics)",
                "Sector & Corporate Breaking News"
            ]
        )

        if st.button("🔄 डेली National & International बातम्या आणा", type="primary"):
            all_daily_news = []
            with st.spinner("ताज्या नॅशनल आणि इंटरनॅशनल बातम्या आणत आहे..."):
                for cat in selected_cats:
                    items = fetch_general_market_news(cat)
                    all_daily_news.extend(items)

            if all_daily_news:
                df_daily_news = pd.DataFrame(all_daily_news)
                st.success(f"एकूण {len(df_daily_news)} ताज्या बातम्या मिळाल्या!")
                st.dataframe(
                    df_daily_news,
                    column_config={
                        "English_News": st.column_config.LinkColumn("English बातमी", display_text="Read Full (EN)"),
                        "Marathi_News": st.column_config.LinkColumn("मराठी बातमी", display_text="मराठीत वाचा (MR)")
                    },
                    use_container_width=True,
                    hide_index=True
                )

                if auto_tg_send:
                    now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                    tg_news = [f"📰 DAILY NATIONAL & INTERNATIONAL NEWS ({now_str} IST)\n"]
                    for item in all_daily_news[:15]:
                        tg_news.append(
                            f"• [{item['Category']}] {item['Sentiment']} — {item['Headline']} ({item['Source']})"
                        )
                    if send_telegram_alert("\n".join(tg_news), tg_bot_token, tg_chat_id):
                        st.toast("📲 डेली मार्केट न्यूज अलर्ट Telegram वर पाठवला!")
            else:
                st.info("सध्या बातम्या लोड होऊ शकल्या नाहीत. कृपया थोड्या वेळाने पुन्हा प्रयत्न करा.")

    with news_sub2:
        st.markdown("या विभागात **शनिवार व रविवारच्या** ताज्या बातम्या तपासून सोमवारी कोणत्या F&O स्टॉकमध्ये **Bullish** किंवा **Bearish** हालचाल होऊ शकते याचा अंदाज दिला जातो.")
        news_limit = st.slider("किती F&O स्टॉक्सच्या शनिवार-रविवार बातम्या तपासायच्या?", 20, len(stock_list), 60, 10)

        if st.button("📰 शनिवार-रविवार न्यूज स्कॅन करा (सोमवारचा अंदाज)"):
            weekend_hits = []
            progress_n = st.progress(0)
            status_n = st.empty()

            target_stocks = stock_list[:news_limit]
            for idx, (_, short_name, sector) in enumerate(target_stocks):
                status_n.text(f"शनिवार-रविवार बातम्या तपासत आहे: {short_name} ({idx + 1}/{len(target_stocks)})")
                news_items = fetch_stock_news(short_name, weekend_only=True)
                if news_items:
                    bull_cnt = sum(1 for n in news_items if "Bullish" in n["sentiment"])
                    bear_cnt = sum(1 for n in news_items if "Bearish" in n["sentiment"])

                    if bull_cnt > bear_cnt:
                        monday_bias = "🟢 Bullish शक्यता"
                    elif bear_cnt > bull_cnt:
                        monday_bias = "🔴 Bearish शक्यता"
                    else:
                        monday_bias = "🟡 Mixed / Watch"

                    weekend_hits.append({
                        "Monday_Outlook": monday_bias,
                        "Stock": short_name,
                        "Sector": sector,
                        "Source": news_items[0]["source"],
                        "Top_Weekend_Headline": news_items[0]["title"],
                        "Published_IST": news_items[0]["published"],
                        "English_News": news_items[0]["eng_link"],
                        "Marathi_News": news_items[0]["mar_link"],
                        "All_News": news_items
                    })
                progress_n.progress((idx + 1) / len(target_stocks))

            status_n.text("शनिवार-रविवार बातम्यांचे विश्लेषण पूर्ण झाले.")
            if weekend_hits:
                st.success(f"📌 शनिवार-रविवारच्या बातम्या असलेले {len(weekend_hits)} F&O स्टॉक्स सापडले!")
                summary_df = pd.DataFrame(weekend_hits)[[
                    "Monday_Outlook", "Stock", "Sector", "Source", "Published_IST",
                    "Top_Weekend_Headline", "English_News", "Marathi_News"
                ]]
                st.dataframe(
                    summary_df,
                    column_config={
                        "English_News": st.column_config.LinkColumn("English बातमी", display_text="Read Full (EN)"),
                        "Marathi_News": st.column_config.LinkColumn("मराठी बातमी", display_text="मराठीत वाचा (MR)")
                    },
                    use_container_width=True,
                    hide_index=True
                )

                if auto_tg_send:
                    now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                    tg_wk = [f"📅 WEEKEND STOCK NEWS ALERT ({now_str} IST)\n"]
                    for w in weekend_hits[:15]:
                        tg_wk.append(f"• {w['Monday_Outlook']} | {w['Stock']}: {w['Top_Weekend_Headline']}")
                    if send_telegram_alert("\n".join(tg_wk), tg_bot_token, tg_chat_id):
                        st.toast("📲 वीकेंड स्टॉक न्यूज अलर्ट Telegram वर पाठवला!")

                st.subheader("सविस्तर बातम्या (English & मराठी लिंकसह)")
                for item in weekend_hits:
                    with st.expander(f"{item['Monday_Outlook']} | {item['Stock']} ({item['Sector']})", expanded=True):
                        for n in item["All_News"]:
                            st.markdown(
                                f"- **{n['sentiment']}** ({n['published']} | *{n['source']}*): **{n['title']}**  \n"
                                f"  👉 [🇬🇧 पूर्ण बातमी वाचा (English)]({n['eng_link']}) &nbsp;|&nbsp; [🇮🇳 मराठीत बातमी वाचा (Marathi)]({n['mar_link']})"
                            )
            else:
                st.info("निवडलेल्या स्टॉक्ससाठी आत्तापर्यंत शनिवार-रविवारची मोठी बातमी आढळली नाही. वरचा स्लायडर वाढवून सर्व स्टॉक्स तपासा.")
