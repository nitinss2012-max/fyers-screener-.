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

st.set_page_config(page_title="Fyers 218 F&O Screener", layout="wide")
st.title("📈 Fyers Breakout & Follow-up Screener (F&O)")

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


@st.cache_data(ttl=1800)
def fetch_stock_news(symbol_name):
    """Google News RSS मधून स्टॉकच्या ताज्या २ बातम्या मिळवणे"""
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


store = load_store()
today_str = datetime.now(IST).strftime("%Y-%m-%d")
is_today_valid = bool(store["access_token"]) and (store["token_date"] == today_str)

if is_today_valid:
    st.success(f"✅ आजचा ({today_str}) Access Token सक्रिय आहे! थेट स्कॅन सुरू करा.")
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

# २. स्क्रीनर फिल्टर स्लाइडर्स
with st.expander("⚙️ Screener Filters (निकष बदला)", expanded=True):
    col1, col2, col3 = st.columns(3)
    with col1:
        max_range_pct = st.slider("कमाल कन्सोलिडेशन रेंज (%)", min_value=4.0, max_value=15.0, value=9.0, step=0.5)
    with col2:
        min_vol_mult = st.slider("1D व्हॉल्यूम स्पाइक (सरासरीच्या पट)", min_value=1.2, max_value=3.0, value=1.5, step=0.1)
    with col3:
        scan_mode = st.selectbox("5m स्कॅन मोड", ["संपूर्ण दिवसभर (Full Last Session)", "फक्त शेवटच्या १० मिनिटांत (Live Latest)"])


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


st.divider()
stock_list = load_stock_universe("fno_stocks.csv")
st.caption(f"एकूण स्कॅन होणारे युनिक F&O स्टॉक्स: {len(stock_list)}")

if st.button("🚀 स्कॅन सुरू करा (Run Screener)"):
    current_store = load_store()
    active_token = current_store.get("access_token", "").strip()
    active_cid = current_store.get("client_id", "").strip()

    if not active_token or not active_cid:
        st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
    else:
        fyers = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
        matches = []
        progress = st.progress(0)
        status_text = st.empty()
        is_full_day = scan_mode.startswith("संपूर्ण")

        for idx, (fyers_symbol, short_name, sector) in enumerate(stock_list):
            status_text.text(f"स्कॅनिंग: {short_name} ({idx + 1}/{len(stock_list)})")
            try:
                df_d = get_candles(fyers, fyers_symbol, "D", 60)
                df_5m = get_candles(fyers, fyers_symbol, "5", 7)
                if not df_d.empty and not df_5m.empty:
                    daily_ok, rel_vol, range_pct = check_daily_setup(df_d, max_range_pct, min_vol_mult)
                    intraday_ok, trig_time = check_5min_followup(df_5m, full_day=is_full_day)
                    if daily_ok and intraday_ok:
                        matches.append({
                            "Stock": short_name,
                            "Sector": sector,
                            "Breakout_Time": trig_time,
                            "LTP": round(df_5m["close"].iloc[-1], 2),
                            "15D_Range%": f"{range_pct}%",
                            "1D_Vol": f"{rel_vol}x",
                            "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
                        })
                time.sleep(0.15)
            except Exception:
                pass
            progress.progress((idx + 1) / len(stock_list))

        status_text.text("स्कॅनिंग पूर्ण झाले.")
        if matches:
            st.success(f"🎉 एकूण {len(matches)} स्टॉक्स सापडले!")
            df_res = pd.DataFrame(matches)
            st.dataframe(
                df_res,
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True
            )

            st.subheader("📰 जुळलेल्या स्टॉक्सच्या ताज्या बातम्या (News)")
            for item in matches:
                sym = item["Stock"]
                with st.expander(f"📌 {sym} ({item['Sector']}) - ₹{item['LTP']} | Vol: {item['1D_Vol']}", expanded=True):
                    news_items = fetch_stock_news(sym)
                    if news_items:
                        for title, link in news_items:
                            st.markdown(f"- [{title}]({link})")
                    else:
                        st.caption("या स्टॉकसाठी लगेचची मोठी बातमी सापडली नाही.")
        else:
            st.info("सध्या दिलेल्या फिल्टरनुसार कोणताही स्टॉक सापडला नाही. वरचे स्लाइडर्स थोडे सैल करून पुन्हा तपासा.")
