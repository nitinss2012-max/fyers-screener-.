import concurrent.futures
import email.utils
import json
import os
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
import pandas as pd
import requests
import streamlit as st
from fyers_apiv3 import fyersModel

st.set_page_config(page_title="Fyers F&O Screener & Weekend News", layout="wide")
st.title("📈 Fyers F&O Breakout Screener & Weekend News Radar")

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
    "order win", "wins order", "bagged", "bags order", "contract", "approval", "usfda",
    "dividend", "bonus", "buyback", "upgrade", "outperform", "buy rating", "target price raised",
    "profit jumps", "profit surges", "net profit up", "revenue up", "expansion", "acquisition",
    "acquires", "joint venture", "partnership", "record high", "stake buy", "nod for", "clearance",
    "launch", "commissioned", "new plant", "investment", "mou signed"
]

BEARISH_WORDS = [
    "sebi", "penalty", "fine", "raid", "ed ", "income tax", "tax demand", "notice",
    "loss", "profit falls", "profit drops", "downgrade", "underperform", "sell rating",
    "resigns", "resignation", "step down", "default", "recall", "ban", "suspended",
    "investigation", "probe", "fire", "accident", "strike", "shutdown", "block deal",
    "pledge", "fraud", "warning letter", "observation"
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


def classify_sentiment(headline):
    h_low = headline.lower()
    b_hits = [w for w in BULLISH_WORDS if w in h_low]
    s_hits = [w for w in BEARISH_WORDS if w in h_low]
    if len(b_hits) > len(s_hits):
        return "🟢 Bullish", ", ".join(b_hits[:2])
    if len(s_hits) > len(b_hits):
        return "🔴 Bearish", ", ".join(s_hits[:2])
    return "🟡 Neutral / Watch", "General News"


def get_weekend_window(now_ist):
    """सध्याच्या किंवा सर्वात अलीकडच्या शनिवार-रविवारची तारीख श्रेणी काढणे"""
    wd = now_ist.weekday()  # Mon=0 ... Sat=5, Sun=6
    if wd == 5:
        sat_date = now_ist.date()
    elif wd == 6:
        sat_date = (now_ist - timedelta(days=1)).date()
    else:
        days_since_sat = (wd + 2) % 7
        sat_date = (now_ist - timedelta(days=days_since_sat)).date()
    sun_date = sat_date + timedelta(days=1)
    return sat_date, sun_date


def fetch_weekend_news_for_stock(stock_tuple):
    """एका स्टॉकसाठी फक्त शनिवार-रविवारच्या बातम्या आणि Bullish/Bearish अंदाज तपासणे"""
    _, short_name, sector = stock_tuple
    now_ist = datetime.now(IST)
    sat_date, sun_date = get_weekend_window(now_ist)
    results = []
    try:
        query = urllib.parse.quote(f'"{short_name}" NSE OR share OR stock')
        url = f"https://news.google.com/rss/search?q={query}+when:3d&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:5]:
                title_el = item.find("title")
                link_el = item.find("link")
                pub_el = item.find("pubDate")
                if title_el is None or link_el is None or pub_el is None:
                    continue
                pub_dt = email.utils.parsedate_to_datetime(pub_el.text).astimezone(IST)
                if pub_dt.date() in (sat_date, sun_date):
                    title_txt = title_el.text.strip()
                    if short_name.lower() not in title_txt.lower():
                        continue
                    bias, trigger = classify_sentiment(title_txt)
                    day_label = "शनिवार (Sat)" if pub_dt.weekday() == 5 else "रविवार (Sun)"
                    results.append({
                        "Stock": short_name,
                        "Sector": sector,
                        "Monday_Bias": bias,
                        "Day_Time": f"{day_label} {pub_dt.strftime('%H:%M')}",
                        "Trigger": trigger,
                        "Headline": title_txt,
                        "Link": link_el.text.strip(),
                        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
                    })
                    break  # प्रत्येक स्टॉकची सर्वात महत्त्वाची ताजी वीकेंड बातमी घेणे
    except Exception:
        pass
    return results


@st.cache_data(ttl=1800)
def fetch_stock_news(symbol_name):
    try:
        query = urllib.parse.quote(f"{symbol_name} share price NSE stock news")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            items = root.findall(".//item")[:2]
            news_list = []
            for item in items:
                title = item.find("title").text if item.find("title") is not None else ""
                link = item.find("link").text if item.find("link") is not None else ""
                if title and link:
                    news_list.append((title, link))
            return news_list
    except Exception:
        pass
    return []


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


def check_daily_setup(df_daily, range_limit, vol_mult):
    if len(df_daily) < 25:
        return False, 0.0, 0.0
    recent_15 = df_daily.iloc[-16:-1]
    high_15 = recent_15["high"].max()
    low_15 = recent_15["low"].min()
    if low_15 <= 0:
        return False, 0.0, 0.0
    range_pct = round(((high_15 - low_15) / low_15) * 100, 2)
    avg_vol_20 = df_daily["volume"].iloc[-21:-1].mean()
    latest_vol = df_daily["volume"].iloc[-1]
    latest_close = df_daily["close"].iloc[-1]

    is_tight_range = range_pct <= range_limit
    is_breakout = latest_close > high_15
    is_vol_spike = avg_vol_20 > 0 and latest_vol >= (avg_vol_20 * vol_mult)
    rel_vol = round(latest_vol / avg_vol_20, 2) if avg_vol_20 > 0 else 0.0
    return (is_tight_range and is_breakout and is_vol_spike), rel_vol, range_pct


def check_5min_followup(df_5m, full_day=True):
    if len(df_5m) < 15:
        return False, None

    if not full_day:
        indices = [len(df_5m) - 2]
    else:
        last_date = df_5m["datetime"].dt.date.iloc[-1]
        today_mask = df_5m["datetime"].dt.date == last_date
        day_indices = df_5m.index[today_mask].tolist()
        indices = [i for i in day_indices if 10 <= i <= len(df_5m) - 2]

    for i in reversed(indices):
        prev_resistance = df_5m["high"].iloc[i - 10:i].max()
        avg_5m_vol = df_5m["volume"].iloc[i - 10:i].mean()
        bo = df_5m.iloc[i]
        fu = df_5m.iloc[i + 1]

        cond_bo = (
            bo["close"] > prev_resistance
            and bo["close"] > bo["open"]
            and (avg_5m_vol == 0 or bo["volume"] > avg_5m_vol * 1.4)
        )
        cond_fu = (
            fu["close"] >= bo["close"]
            and (avg_5m_vol == 0 or fu["volume"] > avg_5m_vol * 1.0)
        )
        if cond_bo and cond_fu:
            return True, fu["datetime"].strftime("%d-%m %H:%M")

    return False, None


stock_list = load_stock_universe("fno_stocks.csv")

tab_weekend, tab_technical = st.tabs([
    "📅 शनिवार-रविवार न्यूज (Monday Bullish/Bearish)",
    "📊 Fyers Technical Breakout Screener"
])

# ==========================================
# TAB 1: शनिवार-रविवार बातम्या आणि सोमवारचा अंदाज
# ==========================================
with tab_weekend:
    sat_d, sun_d = get_weekend_window(datetime.now(IST))
    st.subheader(f"🗓️ वीकेंड न्यूज स्कॅनर ({sat_d.strftime('%d-%b')} शनिवार ते {sun_d.strftime('%d-%b')} रविवार)")
    st.caption("हा स्कॅनर Fyers टोकनशिवाय चालतो आणि शनिवार-रविवारी बातम्यांमध्ये आलेल्या F&O स्टॉक्सचा सोमवारचा संभाव्य कल (Bullish/Bearish) दाखवतो.")

    filter_bias = st.radio(
        "फिल्टर निवडा:",
        ["सर्व बातम्या (All)", "🟢 फक्त Bullish", "🔴 फक्त Bearish"],
        horizontal=True
    )

    if st.button("🔍 वीकेंड बातम्या स्कॅन करा (Scan Weekend News)"):
        news_matches = []
        prog_bar = st.progress(0)
        info_txt = st.empty()
        info_txt.text("सर्व F&O स्टॉक्सच्या शनिवार-रविवारच्या बातम्या तपासत आहे...")

        with concurrent.futures.ThreadPoolExecutor(max_workers=15) as executor:
            futures = {executor.submit(fetch_weekend_news_for_stock, stk): stk for stk in stock_list}
            done_count = 0
            for fut in concurrent.futures.as_completed(futures):
                done_count += 1
                res_items = fut.result()
                if res_items:
                    news_matches.extend(res_items)
                if done_count % 10 == 0 or done_count == len(stock_list):
                    prog_bar.progress(done_count / len(stock_list))

        info_txt.text("वीकेंड बातम्यांचे स्कॅनिंग पूर्ण झाले!")

        if filter_bias == "🟢 फक्त Bullish":
            news_matches = [m for m in news_matches if "Bullish" in m["Monday_Bias"]]
        elif filter_bias == "🔴 फक्त Bearish":
            news_matches = [m for m in news_matches if "Bearish" in m["Monday_Bias"]]

        if news_matches:
            # Bullish आणि Bearish आधी दाखवण्यासाठी क्रमवारी
            priority = {"🟢 Bullish": 0, "🔴 Bearish": 1, "🟡 Neutral / Watch": 2}
            news_matches.sort(key=lambda x: priority.get(x["Monday_Bias"], 3))

            st.success(f"शनिवार-रविवारच्या बातम्यांमध्ये एकूण {len(news_matches)} F&O स्टॉक्स सापडले!")
            df_news = pd.DataFrame(news_matches)
            st.dataframe(
                df_news[["Stock", "Sector", "Monday_Bias", "Day_Time", "Trigger", "Headline", "Link", "Chart"]],
                column_config={
                    "Link": st.column_config.LinkColumn("बातमी वाचा", display_text="Read News"),
                    "Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart"),
                },
                use_container_width=True,
                hide_index=True
            )
        else:
            st.info("सध्या निवडलेल्या कालावधीत/फिल्टरमध्ये कोणतीही मोठी वीकेंड बातमी सापडली नाही.")

# ==========================================
# TAB 2: Fyers Technical Breakout Screener
# =======
