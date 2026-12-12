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
st.title("📈 Fyers Candlestick Pattern, Weekend News & 3M 5m Momentum")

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

                if " - " in raw_title:
                    parts = raw_title.rsplit(" - ", 1)
                    clean_title = parts[0].strip()
                    if not source_name:
                        source_name = parts[1].strip()
                else:
                    clean_title = raw_title.strip()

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

                sentiment, score = classify_headline_sentiment(clean_title)
                eng_link, mar_link = build_readable_links(clean_title, source_name, rss_link)

                news_list.append({
                    "title": clean_title,
                    "source": source_name or "News",
                    "eng_link": eng_link,
                    "mar_link": mar_link,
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
        rows = [("RELIANCE", "Oil & Gas"), ("TCS", "IT"), ("SBIN", "Financial Services")]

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


def get_chunked_5m_candles(fyers, symbol, total_days=92, chunk_days=25):
    """गेल्या ३ महिन्यांचा (सुमारे ९२ दिवसांचा) 5m डेटा तुकड्यांमध्ये सुरक्षितपणे मिळवणे"""
    end_dt = datetime.now(IST)
    start_dt = end_dt - timedelta(days=total_days)
    frames = []
    cur_start = start_dt

    while cur_start < end_dt:
        cur_end = min(cur_start + timedelta(days=chunk_days), end_dt)
        data = {
            "symbol": symbol,
            "resolution": "5",
            "date_format": "1",
            "range_from": cur_start.strftime("%Y-%m-%d"),
            "range_to": cur_end.strftime("%Y-%m-%d"),
            "cont_flag": "1"
        }
        try:
            res = fyers.history(data=data)
            if res.get("s") == "ok" and "candles" in res and len(res["candles"]) > 0:
                df_part = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
                frames.append(df_part)
        except Exception:
            pass
        cur_start = cur_end + timedelta(days=1)
        time.sleep(0.15)

    if not frames:
        return pd.DataFrame()

    df_all = pd.concat(frames, ignore_index=True)
    df_all = df_all.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    df_all["datetime"] = pd.to_datetime(df_all["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
    return df_all


def classify_single_candle_pattern(c0, c1):
    """कोणत्याही दोन सलग कॅन्डल्सवरून Bullish किंवा Bearish कॅन्डलस्टिक पॅटर्न ओळखणे"""
    o0, cl0 = c0["open"], c0["close"]
    o1, h1, l1, cl1 = c1["open"], c1["high"], c1["low"], c1["close"]
    total_range = h1 - l1
    if total_range <= 0 or cl1 <= 0:
        return None, None

    body = abs(cl1 - o1)
    upper_wick = h1 - max(o1, cl1)
    lower_wick = min(o1, cl1) - l1
    body_ratio = body / total_range

    # Bullish Patterns
    if (cl0 < o0) and (cl1 > o1) and (o1 <= cl0) and (cl1 >= o0) and (body_ratio >= 0.55):
        return "Bullish", "Bullish Engulfing"
    if (lower_wick >= body * 2.0) and (upper_wick <= body * 0.4) and (cl1 >= o1):
        return "Bullish", "Hammer"
    if (cl1 > o1) and (body_ratio >= 0.72):
        return "Bullish", "Strong Bullish"

    # Bearish Patterns
    if (cl0 > o0) and (cl1 < o1) and (o1 >= cl0) and (cl1 <= o0) and (body_ratio >= 0.55):
        return "Bearish", "Bearish Engulfing"
    if (upper_wick >= body * 2.0) and (lower_wick <= body * 0.4) and (cl1 <= o1):
        return "Bearish", "Shooting Star"
    if (cl1 < o1) and (body_ratio >= 0.72):
        return "Bearish", "Strong Bearish"

    return None, None


def analyze_3m_5min_momentum(df_5m, min_move_pct=1.5, lookahead_candles=6, dir_choice="दोन्ही (Bullish & Bearish)"):
    """
    गेल्या ३ महिन्यांच्या 5m डेटावर प्रत्येक कॅन्डलस्टिक पॅटर्ननंतर किती % मोमेंटम झाली हे मोजणे.
    फक्त त्याच ट्रेडिंग दिवसातील पुढील कॅन्डल्स तपासल्या जातात (ओव्हरनाईट गॅप मिसलीड होऊ नये म्हणून).
    """
    events = []
    if df_5m.empty or len(df_5m) < 20:
        return events

    dates = df_5m["datetime"].dt.date.tolist()

    for i in range(1, len(df_5m) - lookahead_candles):
        c0 = df_5m.iloc[i - 1]
        c1 = df_5m.iloc[i]
        bias, pat_name = classify_single_candle_pattern(c0, c1)
        if not bias:
            continue
        if dir_choice == "फक्त Bullish" and bias != "Bullish":
            continue
        if dir_choice == "फक्त Bearish" and bias != "Bearish":
            continue

        entry_price = c1["close"]
        if entry_price <= 0:
            continue

        # त्याच दिवसातील पुढील N कॅन्डल्स घ्या
        cur_day = dates[i]
        future_slice = df_5m.iloc[i + 1 : i + 1 + lookahead_candles]
        same_day_future = future_slice[future_slice["datetime"].dt.date == cur_day]
        if same_day_future.empty:
            continue

        if bias == "Bullish":
            max_fav_price = same_day_future["high"].max()
            move_pct = ((max_fav_price - entry_price) / entry_price) * 100
        else:
            min_fav_price = same_day_future["low"].min()
            move_pct = ((entry_price - min_fav_price) / entry_price) * 100

        good_move = move_pct >= min_move_pct
        events.append({
            "DateTime": c1["datetime"].strftime("%Y-%m-%d %H:%M"),
            "Direction": "🟢 Bullish" if bias == "Bullish" else "🔴 Bearish",
            "Pattern": pat_name,
            "Entry": round(entry_price, 2),
            "Max_Move_%": round(move_pct, 2),
            "Good_Momentum": "✅ होय" if good_move else "❌ नाही",
            "_is_good": good_move
        })

    return events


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


stock_list = load_stock_universe("fno_stocks.csv")
st.caption(f"एकूण F&O स्टॉक्स: {len(stock_list)}")

tab1, tab2, tab3 = st.tabs([
    "🕯️ 1D Candlestick + 5m Confirmation",
    "📰 शनिवार-रविवार न्यूज (सोमवारचा अंदाज)",
    "📊 3M 5m Candlestick Momentum"
])

# ==================== TAB 1: 1D CANDLESTICK + 5M CONFIRMATION ====================
with tab1:
    col1, col2, col3 = st.columns(3)
    with col1:
        min_vol_mult = st.slider("1D किमान व्हॉल्यूम (सरासरीच्या पट)", 1.0, 3.0, 1.3, 0.1)
    with col2:
        bias_filter = st.selectbox("दिशा निवडा (Direction)", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])
    with col3:
        scan_mode = st.selectbox("5m कन्फर्मेशन मोड", ["संपूर्ण दिवसभर (Full Last Session)", "फक्त शेवटच्या १० मिनिटांत (Live)"])

    if st.button(" Candlestick स्कॅन सुरू करा"):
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
                    df_d = get_candles(fyers, fyers_symbol, "D", 45)
                    df_5m = get_candles(fyers, fyers_symbol, "5", 7)
                    if not df_d.empty and not df_5m.empty:
                        bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=min_vol_mult)
                        if bias:
                            if bias_filter == "फक्त Bullish" and bias != "Bullish":
                                pass
                            elif bias_filter == "फक्त Bearish" and bias != "Bearish":
                                pass
                            else:
                                confirmed, trig_time = check_5min_confirmation(df_5m, bias, full_day=is_full_day)
                                if confirmed:
                                    matches.append({
                                        "Signal": "🟢 Bullish" if bias == "Bullish" else "🔴 Bearish",
                                        "Stock": short_name,
                                        "Sector": sector,
                                        "1D_Pattern": pattern_name,
                                        "5m_Confirm_Time": trig_time,
                                        "LTP": round(df_5m["close"].iloc[-1], 2),
                                        "1D_Vol": f"{rel_vol}x",
                                        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
                                    })
                    time.sleep(0.15)
                except Exception:
                    pass
                progress.progress((idx + 1) / len(stock_list))

            status_text.text("स्कॅनिंग पूर्ण झाले.")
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

# ==================== TAB 2: WEEKEND NEWS -> MONDAY OUTLOOK ====================
with tab2:
    st.markdown("या टॅबमध्ये **शनिवार व रविवारच्या** ताज्या बातम्या तपासून सोमवारी कोणत्या F&O स्टॉकमध्ये **Bullish** किंवा **Bearish** हालचाल होऊ शकते याचा अंदाज दिला जातो.")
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

# ==================== TAB 3: 3-MONTH 5M CANDLESTICK MOMENTUM ====================
with tab3:
    st.markdown("गेल्या **३ महिन्यांत (सुमारे ९० दिवस)** **5-Minute (`5m`)** टाइम फ्रेमवर Bullish किंवा Bearish कॅन्डलस्टिक पॅटर्न बनल्यानंतर किती वेळा **चांगली मोमेंटम** झाली हे येथे तपासा.")

    stock_names = [s[1] for s in stock_list]
    name_to_tuple = {s[1]: s for s in stock_list}

    mode_3m = st.radio(
        "काय तपासायचे आहे?",
        ["एखाद्या विशिष्ट स्टॉकचा ३ महिन्यांचा अहवाल", "अनेक स्टॉक्सची तुलना (Batch Scan)"],
        horizontal=True
    )

    c1, c2, c3 = st.columns(3)
    with c1:
        dir_3m = st.selectbox("कॅन्डलस्टिक दिशा", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"], key="dir_3m")
    with c2:
        min_move_pct = st.slider("चांगल्या मोमेंटमसाठी किमान हालचाल (%)", 0.5, 5.0, 1.5, 0.25)
    with c3:
        lookahead_n = st.slider("पॅटर्ननंतर किती 5m कॅन्डल्स तपासायच्या?", 3, 18, 6, 1)

    if mode_3m == "एखाद्या विशिष्ट स्टॉकचा ३ महिन्यांचा अहवाल":
        selected_stock = st.selectbox("स्टॉक निवडा", stock_names, index=0)
        if st.button("📊 ३ महिन्यांचा 5m मोमेंटम अहवाल काढा"):
            current_store = load_store()
            active_token = current_store.get("access_token", "").strip()
            active_cid = current_store.get("client_id", "").strip()

            if not active_token or not active_cid:
                st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
            else:
                fyers = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
                fyers_sym, short_name, sec_name = name_to_tuple[selected_stock]
                with st.spinner(f"{short_name} चा गेल्या ३ महिन्यांचा 5m डेटा वाचून विश्लेषण करत आहे..."):
                    df_5m_3m = get_chunked_5m_candles(fyers, fyers_sym, total_days=92, chunk_days=25)
                    events = analyze_3m_5min_momentum(df_5m_3m, min_move_pct=min_move_pct, lookahead_candles=lookahead_n, dir_choice=dir_3m)

                if events:
                    total_pat = len(events)
                    good_cnt = sum(1 for e in events if e["_is_good"])
                    win_rate = round((good_cnt / total_pat) * 100, 1)

                    m1, m2, m3 = st.columns(3)
                    m1.metric("एकूण 5m पॅटर्न्स (३ महिने)", total_pat)
                    m2.metric(f"चांगली मोमेंटम (≥{min_move_pct}%)", good_cnt)
                    m3.metric("चांगल्या मोमेंटमचा दर (Win Rate)", f"{win_rate}%")

                    df_ev = pd.DataFrame(events).drop(columns=["_is_good"])
                    st.dataframe(df_ev, use_container_width=True, hide_index=True)
                else:
                    st.info("या स्टॉकसाठी गेल्या ३ महिन्यांत दिलेल्या निकषानुसार 5m पॅटर्न्स सापडले नाहीत किंवा डेटा उपलब्ध नाही.")
    else:
        batch_count = st.slider("किती स्टॉक्सचा 3M 5m डेटा तपासायचा?", 5, 40, 15, 5)
        if st.button("📈 निवडक स्टॉक्सचा 3M मोमेंटम स्कॅन सुरू करा"):
            current_store = load_store()
            active_token = current_store.get("access_token", "").strip()
            active_cid = current_store.get("client_id", "").strip()

            if not active_token or not active_cid:
                st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
            else:
                fyers = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
                summary_rows = []
                prog_3m = st.progress(0)
                stat_3m = st.empty()
                subset = stock_list[:batch_count]

                for idx, (fyers_sym, short_name, sec_name) in enumerate(subset):
                    stat_3m.text(f"3M 5m विश्लेषण: {short_name} ({idx + 1}/{len(subset)})")
                    try:
                        df_5m_3m = get_chunked_5m_candles(fyers, fyers_sym, total_days=92, chunk_days=25)
                        evs = analyze_3m_5min_momentum(df_5m_3m, min_move_pct=min_move_pct, lookahead_candles=lookahead_n, dir_choice=dir_3m)
                        if evs:
                            tot = len(evs)
                            gd = sum(1 for x in evs if x["_is_good"])
                            rate = round((gd / tot) * 100, 1)
                            summary_rows.append({
                                "Stock": short_name,
                                "Sector": sec_name,
                                "Total_5m_Patterns": tot,
                                f"Good_Moves_(≥{min_move_pct}%)": gd,
                                "Success_Rate_%": rate
                            })
                    except Exception:
                        pass
                    prog_3m.progress((idx + 1) / len(subset))

                stat_3m.text("3M 5m स्कॅनिंग पूर्ण झाले.")
                if summary_rows:
                    df_sum = pd.DataFrame(summary_rows).sort_values(by="Success_Rate_%", ascending=False)
                    st.dataframe(df_sum, use_container_width=True, hide_index=True)
                else:
                    st.info("निवडलेल्या स्टॉक्ससाठी डेटा किंवा पॅटर्न्स सापडले नाहीत.")
            
