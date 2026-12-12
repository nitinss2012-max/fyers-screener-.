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

st.set_page_config(page_title="Fyers F&O Candlestick & Weekend News Screener", layout="wide")
st.title("📈 Fyers Candlestick Pattern & Weekend News Screener (F&O)")

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
DEFAULT_REDIRECT_URI = "https://trade.fyers.in/api-login/redirect-uri/index.html"

FNO_FALLBACK = [
    ("360ONE", "Financial Services"), ("ABB", "Capital Goods"), ("ABCAPITAL", "Financial Services"),
    ("ADANIENSOL", "Power"), ("ADANIENT", "Metals & Mining"), ("ADANIGREEN", "Power"),
    ("ADANIPORTS", "Services"), ("ADANIPOWER", "Power"), ("ALKEM", "Healthcare"),
    ("AMBER", "Consumer Durables"), ("AMBUJACEM", "Construction Materials"), ("ANGELONE", "Financial Services"),
    ("APLAPOLLO", "Capital Goods"), ("APOLLOHOSP", "Healthcare"), ("ASHOKLEY", "Automobile"),
    ("ASIANPAINT", "Consumer Durables"), ("ASTRAL", "Capital Goods"), ("AUBANK", "Financial Services"),
    ("AUROPHARMA", "Healthcare"), ("AXISBANK", "Financial Services"), ("BAJAJ-AUTO", "Automobile"),
    ("BAJAJFINSV", "Financial Services"), ("BAJAJHLDNG", "Financial Services"), ("BAJFINANCE", "Financial Services"),
    ("BANDHANBNK", "Financial Services"), ("BANKBARODA", "Financial Services"), ("BANKINDIA", "Financial Services"),
    ("BDL", "Capital Goods"), ("BEL", "Capital Goods"), ("BHARATFORG", "Automobile"),
    ("BHARTIARTL", "Telecom"), ("BHEL", "Capital Goods"), ("BIOCON", "Healthcare"),
    ("BLUESTARCO", "Consumer Durables"), ("BOSCHLTD", "Automobile"), ("BPCL", "Oil & Gas"),
    ("BRITANNIA", "FMCG"), ("BSE", "Financial Services"), ("CAMS", "Financial Services"),
    ("CANBK", "Financial Services"), ("CDSL", "Financial Services"), ("CGPOWER", "Capital Goods"),
    ("CHOLAFIN", "Financial Services"), ("CIPLA", "Healthcare"), ("COALINDIA", "Oil & Gas"),
    ("COCHINSHIP", "Capital Goods"), ("COFORGE", "IT"), ("COLPAL", "FMCG"),
    ("CONCOR", "Services"), ("COROMANDEL", "Chemicals"), ("CROMPTON", "Consumer Durables"),
    ("CUB", "Financial Services"), ("CUMMINSIND", "Capital Goods"), ("CYIENT", "IT"),
    ("DABUR", "FMCG"), ("DALBHARAT", "Construction Materials"), ("DELHIVERY", "Services"),
    ("DIVISLAB", "Healthcare"), ("DIXON", "Consumer Durables"), ("DLF", "Realty"),
    ("DMART", "Consumer Services"), ("DRREDDY", "Healthcare"), ("EICHERMOT", "Automobile"),
    ("ETERNAL", "Consumer Services"), ("EXIDEIND", "Automobile"), ("FEDERALBNK", "Financial Services"),
    ("FORTIS", "Healthcare"), ("GAIL", "Oil & Gas"), ("GLENMARK", "Healthcare"),
    ("GMRAIRPORT", "Services"), ("GODREJCP", "FMCG"), ("GODREJPROP", "Realty"),
    ("GRANULES", "Healthcare"), ("GRASIM", "Construction Materials"), ("HAL", "Capital Goods"),
    ("HAVELLS", "Consumer Durables"), ("HCLTECH", "IT"), ("HDFCAMC", "Financial Services"),
    ("HDFCBANK", "Financial Services"), ("HDFCLIFE", "Financial Services"), ("HEROMOTOCO", "Automobile"),
    ("HFCL", "Telecom"), ("HINDALCO", "Metals & Mining"), ("HINDCOPPER", "Metals & Mining"),
    ("HINDPETRO", "Oil & Gas"), ("HINDUNILVR", "FMCG"), ("HINDZINC", "Metals & Mining"),
    ("HUDCO", "Financial Services"), ("ICICIBANK", "Financial Services"), ("ICICIGI", "Financial Services"),
    ("ICICIPRULI", "Financial Services"), ("IDEA", "Telecom"), ("IDFCFIRSTB", "Financial Services"),
    ("IEX", "Financial Services"), ("IGL", "Oil & Gas"), ("IIFL", "Financial Services"),
    ("INDHOTEL", "Consumer Services"), ("INDIANB", "Financial Services"), ("INDIGO", "Services"),
    ("INDUSINDBK", "Financial Services"), ("INDUSTOWER", "Telecom"), ("INFY", "IT"),
    ("IOC", "Oil & Gas"), ("IRB", "Construction"), ("IRCTC", "Consumer Services"),
    ("IRFC", "Financial Services"), ("ITC", "FMCG"), ("JINDALSTEL", "Metals & Mining"),
    ("JIOFIN", "Financial Services"), ("JSWENERGY", "Power"), ("JSWSTEEL", "Metals & Mining"),
    ("JUBLFOOD", "Consumer Services"), ("KALYANKJIL", "Consumer Durables"), ("KAYNES", "Capital Goods"),
    ("KEI", "Capital Goods"), ("KFINTECH", "Financial Services"), ("KOTAKBANK", "Financial Services"),
    ("KPITTECH", "IT"), ("LAURUSLABS", "Healthcare"), ("LICHSGFIN", "Financial Services"),
    ("LICI", "Financial Services"), ("LODHA", "Realty"), ("LT", "Construction"),
    ("LTF", "Financial Services"), ("LTIM", "IT"), ("LTTS", "IT"),
    ("LUPIN", "Healthcare"), ("M&M", "Automobile"), ("M&MFIN", "Financial Services"),
    ("MANAPPURAM", "Financial Services"), ("MANKIND", "Healthcare"), ("MARICO", "FMCG"),
    ("MARUTI", "Automobile"), ("MAXHEALTH", "Healthcare"), ("MAZDOCK", "Capital Goods"),
    ("MCX", "Financial Services"), ("MFSL", "Financial Services"), ("MGL", "Oil & Gas"),
    ("MOTHERSON", "Automobile"), ("MPHASIS", "IT"), ("MRF", "Automobile"),
    ("MUTHOOTFIN", "Financial Services"), ("NATIONALUM", "Metals & Mining"), ("NAUKRI", "Consumer Services"),
    ("NBCC", "Construction"), ("NCC", "Construction"), ("NESTLEIND", "FMCG"),
    ("NHPC", "Power"), ("NMDC", "Metals & Mining"), ("NTPC", "Power"),
    ("NUVAMA", "Financial Services"), ("NYKAA", "Consumer Services"), ("OBEROIRLTY", "Realty"),
    ("OFSS", "IT"), ("OIL", "Oil & Gas"), ("ONGC", "Oil & Gas"),
    ("PAGEIND", "Textiles"), ("PATANJALI", "FMCG"), ("PAYTM", "Financial Services"),
    ("PERSISTENT", "IT"), ("PETRONET", "Oil & Gas"), ("PFC", "Financial Services"),
    ("PGEL", "Consumer Durables"), ("PHOENIXLTD", "Realty"), ("PIDILITIND", "Chemicals"),
    ("PIIND", "Chemicals"), ("PNB", "Financial Services"), ("PNBHOUSING", "Financial Services"),
    ("POLICYBZR", "Financial Services"), ("POLYCAB", "Capital Goods"), ("POONAWALLA", "Financial Services"),
    ("POWERGRID", "Power"), ("POWERINDIA", "Capital Goods"), ("PPLPHARMA", "Healthcare"),
    ("PRESTIGE", "Realty"), ("RBLBANK", "Financial Services"), ("RECLTD", "Financial Services"),
    ("RELIANCE", "Oil & Gas"), ("RVNL", "Construction"), ("SAIL", "Metals & Mining"),
    ("SAMMAANCAP", "Financial Services"), ("SBICARD", "Financial Services"), ("SBILIFE", "Financial Services"),
    ("SBIN", "Financial Services"), ("SHREECEM", "Construction Materials"), ("SHRIRAMFIN", "Financial Services"),
    ("SIEMENS", "Capital Goods"), ("SJVN", "Power"), ("SOLARINDS", "Chemicals"),
    ("SONACOMS", "Automobile"), ("SRF", "Chemicals"), ("SUNPHARMA", "Healthcare"),
    ("SUPREMEIND", "Capital Goods"), ("SUZLON", "Capital Goods"), ("SYNGENE", "Healthcare"),
    ("TATACHEM", "Chemicals"), ("TATACOMM", "Telecom"), ("TATACONSUM", "FMCG"),
    ("TATAELXSI", "IT"), ("TATAMOTORS", "Automobile"), ("TATAPOWER", "Power"),
    ("TATASTEEL", "Metals & Mining"), ("TATATECH", "IT"), ("TCS", "IT"),
    ("TECHM", "IT"), ("TIINDIA", "Automobile"), ("TITAGARH", "Capital Goods"),
    ("TITAN", "Consumer Durables"), ("TORNTPHARM", "Healthcare"), ("TORNTPOWER", "Power"),
    ("TRENT", "Consumer Services"), ("TVSMOTOR", "Automobile"), ("ULTRACEMCO", "Construction Materials"),
    ("UNIONBANK", "Financial Services"), ("UNITDSPR", "FMCG"), ("UNOMINDA", "Automobile"),
    ("UPL", "Chemicals"), ("VBL", "FMCG"), ("VEDL", "Metals & Mining"),
    ("VOLTAS", "Consumer Durables"), ("WIPRO", "IT"), ("YESBANK", "Financial Services"),
    ("ZYDUSLIFE", "Healthcare")
]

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
    """बातमीच्या शीर्षकावरून Bullish / Bearish / Neutral वर्गीकरण"""
    low = headline.lower()
    b_score = sum(1 for w in BULLISH_WORDS if w in low)
    s_score = sum(1 for w in BEARISH_WORDS if w in low)
    if b_score > s_score:
        return "🟢 Bullish", b_score - s_score
    elif s_score > b_score:
        return "🔴 Bearish", s_score - b_score
    return "⚪ Neutral", 0


@st.cache_data(ttl=1800)
def fetch_stock_news(symbol_name, weekend_only=False):
    """Google News RSS मधून ताज्या किंवा शनिवार-रविवारच्या बातम्या मिळवणे"""
    try:
        query = urllib.parse.quote(f"{symbol_name} share price NSE stock news")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            items = root.findall(".//item")[:6]
            now_ist = datetime.now(IST)
            # या आठवड्याचा शनिवार (weekday 5) आणि रविवार (weekday 6) काढा
            days_since_sat = (now_ist.weekday() - 5) % 7
            sat_start = (now_ist - timedelta(days=days_since_sat)).replace(hour=0, minute=0, second=0, microsecond=0)
            sun_end = sat_start + timedelta(days=2)

            news_list = []
            for item in items:
                title = item.find("title").text if item.find("title") is not None else ""
                link = item.find("link").text if item.find("link") is not None else ""
                pub_raw = item.find("pubDate").text if item.find("pubDate") is not None else ""
                if not (title and link):
                    continue

                pub_ist = None
                pub_label = ""
                if pub_raw:
                    try:
                        pub_dt = parsedate_to_datetime(pub_raw)
                        pub_ist = pub_dt.astimezone(IST)
                        day_name = "शनिवार" if pub_ist.weekday() == 5 else ("रविवार" if pub_ist.weekday() == 6 else pub_ist.strftime("%a"))
                        pub_label = f"{day_name}, {pub_ist.strftime('%d-%m %H:%M')}"
                    except Exception:
                        pass

                if weekend_only:
                    if pub_ist is None or not (sat_start <= pub_ist <= sun_end):
                        continue

                sentiment, score = classify_headline_sentiment(title)
                news_list.append({
                    "title": title,
                    "link": link,
                    "published": pub_label,
                    "sentiment": sentiment,
                    "score": score
                })
                if len(news_list) >= 3:
                    break
            return news_list
    except Exception:
        pass
    return []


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


def load_stock_universe(csv_path="fno_stocks.csv"):
    rows = []
    if os.path.exists(csv_path):
        df_list = pd.read_csv(csv_path)
        for _, row in df_list.iterrows():
            rows.append((str(row["symbol"]).strip(), str(row.get("sector", "F&O")).strip()))
    else:
        rows = FNO_FALLBACK

    seen = set()
    universe = []
    for raw_sym, sector in rows:
        fyers_sym = raw_sym if raw_sym.startswith("NSE:") else f"NSE:{raw_sym}-EQ"
        if fyers_sym in seen:
            continue
        seen.add(fyers_sym)
        short_name = fyers_sym.replace("NSE:", "").replace("-EQ", "")
        universe.append((fyers_sym, short_name, sector if sector else "F&O"))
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


def detect_daily_candlestick(df_daily, min_vol_mult=1.3):
    """
    मागील 1-Day कॅन्डलवर Bullish किंवा Bearish कॅन्डलस्टिक पॅटर्न ओळखणे:
    - Bullish: Bullish Engulfing, Hammer, Strong Bullish Marubozu / Breakout
    - Bearish: Bearish Engulfing, Shooting Star, Strong Bearish Marubozu / Breakdown
    """
    if len(df_daily) < 22:
        return None, None, 0.0

    # मागील पूर्ण झालेली किंवा सक्रिय कॅन्डल (c1) आणि तिच्या आधीची कॅन्डल (c0)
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

    # --- BULLISH PATTERNS ---
    is_bullish_engulfing = (cl0 < o0) and (cl1 > o1) and (o1 <= cl0) and (cl1 >= o0) and (body_ratio >= 0.55)
    is_hammer = (lower_wick >= body * 2.0) and (upper_wick <= body * 0.4) and (cl1 >= o1)
    is_bullish_marubozu = (cl1 > o1) and (body_ratio >= 0.72) and (cl1 > prev_10_high or cl1 > h0)

    if is_bullish_engulfing:
        return "Bullish", "Bullish Engulfing", rel_vol
    if is_hammer:
        return "Bullish", "Hammer", rel_vol
    if is_bullish_marubozu:
        return "Bullish", "Strong Bullish Breakout", rel_vol

    # --- BEARISH PATTERNS ---
    is_bearish_engulfing = (cl0 > o0) and (cl1 < o1) and (o1 >= cl0) and (cl1 <= o0) and (body_ratio >= 0.55)
    is_shooting_star = (upper_wick >= body * 2.0) and (lower_wick <= body * 0.4) and (cl1 <= o1)
    is_bearish_marubozu = (cl1 < o1) and (body_ratio >= 0.72) and (cl1 < prev_10_low or cl1 < l0)

    if is_bearish_engulfing:
        return "Bearish", "Bearish Engulfing", rel_vol
    if is_shooting_star:
        return "Bearish", "Shooting Star", rel_vol
    if is_bearish_marubozu:
        return "Bearish", "Strong Bearish Breakdown", rel_vol

    return None, None, rel_vol


def check_5min_confirmation(df_5m, bias, full_day=True):
    """5-Minute चार्टवर Bullish किंवा Bearish कन्फर्मेशन व फॉलो-अप तपासणे"""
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
            cond_1 = (
                c_trig["close"] > res_level
                and c_trig["close"] > c_trig["open"]
  
