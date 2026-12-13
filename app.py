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
                        from email.utils import parsedate_to_datetime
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


def evaluate_nifty500_stock(
    symbol,
    df,
    min_price=50.0,
    max_price=50000.0,
    min_vol_ratio=1.5,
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

    avg_vol = float(df["volume"].iloc[-21:-1].mean())
    vol_ratio = round(vol_last / avg_vol, 2) if avg_vol > 0 else 0.0
    if vol_ratio < min_vol_ratio:
        return None

    # मागील सुमारे ६ महिन्यांचा (अंदाजे १२६ ट्रेडिंग सेशन्स) उच्चांक आणि रिटेस्ट तपासणी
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


stock_list = load_stock_universe("fno_stocks.csv")
st.caption(f"एकूण F&O स्टॉक्स: {len(stock_list)}")

tab1, tab2, tab3 = st.tabs([
    "🕯️ 1D Candlestick + 5m Confirmation",
    "📰 शनिवार-रविवार न्यूज (सोमवार Bullish/Bearish संभाव्यता)",
    "🎯 Nifty 500 Exact Screener",
])

with tab1:
    col1, col2, col3 = st.columns(3)
    with col1:
        min_vol_mult = st.slider("1D किमान व्हॉल्यूम (सरासरीच्या पट)", 1.0, 3.0, 1.3, 0.1)
    with col2:
        bias_filter = st.selectbox("दिशा निवडा (Direction)", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])
    with col3:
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
                        bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=min_vol_mult)
                        if bias:
                                                     allowed = (
                                bias_filter == "दोन्ही (Bullish & Bearish)"
                                or (bias_filter == "फक्त Bullish" and bias == "Bullish")
                                or (bias_filter == "फक्त Bearish" and bias == "Bearish")
                            )
                            if allowed:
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
                bull_cnt = sum(1 for n in news_items if "Bullish" in n.get("sentiment", ""))
                bear_cnt = sum(1 for n in news_items if "Bearish" in n.get("sentiment", ""))

                if bull_cnt > bear_cnt:
                    monday_bias = "🟢 Bullish शक्यता"
                elif bear_cnt > bull_cnt:
                    monday_bias = "🔴 Bearish शक्यता"
                else:
                    monday_bias = "🟡 Mixed / Watch"

                eng_link, mar_link = build_readable_links(
                    news_items[0].get("title", ""),
                    news_items[0].get("source", ""),
                    news_items[0].get("link", ""),
                )

                weekend_hits.append({
                    "Monday_Outlook": monday_bias,
                    "Stock": short_name,
                    "Sector": sector,
                    "Source": news_items[0].get("source", ""),
                    "Top_Weekend_Headline": news_items[0].get("title", ""),
                    "Published_IST": news_items[0].get("published", ""),
                    "English_News": news_items[0].get("eng_link", eng_link),
                    "Marathi_News": news_items[0].get("mar_link", mar_link),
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
                        sent_txt = n.get("sentiment") or classify_headline_sentiment(n.get("title", ""))[0]
                        e_lnk, m_lnk = build_readable_links(n.get("title", ""), n.get("source", ""), n.get("link", ""))
                        st.markdown(
                            f"- **{sent_txt}** ({n.get('published', '')} | *{n.get('source', '')}*): **{n.get('title', '')}**  \n"
                            f"  👉 [🇬🇧 पूर्ण बातमी वाचा (English)]({n.get('eng_link', e_lnk)}) &nbsp;|&nbsp; [🇮🇳 मराठीत बातमी वाचा (Marathi)]({n.get('mar_link', m_lnk)})"
                        )
        else:
            st.info("निवडलेल्या स्टॉक्ससाठी आत्तापर्यंत शनिवार-रविवारची मोठी बातमी आढळली नाही. वरचा स्लायडर वाढवून सर्व स्टॉक्स तपासा.")

with tab3:
    st.subheader("🎯 Nifty 500 Exact Stock Screener")

    with st.expander("⚙️ Screener Parameters", expanded=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            min_price = st.number_input("Min Price (₹)", min_value=1.0, value=50.0, step=10.0, key="n500_min_p")
            max_price = st.number_input("Max Price (₹)", min_value=10.0, value=50000.0, step=500.0, key="n500_max_p")
        with c2:
            min_vol_ratio = st.slider("Min Volume Spike (x Avg)", 1.0, 5.0, 1.5, 0.1, key="n500_vol")
            retest_tol_pct = st.slider("Retest Tolerance (%)", 0.5, 5.0, 1.5, 0.25, key="n500_ret")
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
                    if "fetch_fyers_history_df" in globals():
                        df_sym = fetch_fyers_history_df(fyers_client, sym, resolution="D", days_back=240)
                    else:
                        df_sym = get_candles(fyers_client, sym, "D", 240)

                    if df_sym is None or df_sym.empty:
                        continue

                    if "evaluate_nifty500_stock" in globals():
                        row = evaluate_nifty500_stock(
                            symbol=sym,
                            df=df_sym,
                            min_price=min_price,
                            max_price=max_price,
                            min_vol_ratio=min_vol_ratio,
                            min_turnover=min_turnover_cr * 1_00_00_000,
                            retest_tolerance=retest_tol_pct / 100.0,
                        )
                    else:
                        last_r = df_sym.iloc[-1]
                        c_p = float(last_r["close"])
                        v_l = float(last_r["volume"])
                        t_over = c_p * v_l
                        avg_v = float(df_sym["volume"].iloc[-21:-1].mean()) if len(df_sym) >= 22 else 0.0
                        v_rat = round(v_l / avg_v, 2) if avg_v > 0 else 0.0
                        lb = df_sym.iloc[-127:-1] if len(df_sym) >= 127 else df_sym.iloc[:-1]
                        h_6m = float(lb["high"].max()) if not lb.empty else c_p
                        tol = retest_tol_pct / 100.0
                        ok_cond = (
                            (min_price <= c_p <= max_price)
                            and (t_over >= min_turnover_cr * 1_00_00_000)
                            and (v_rat >= min_vol_ratio)
                            and (c_p >= h_6m * (1.0 - tol))
                        )
                        row = {
                            "Close": round(c_p, 2),
                            "6M_High": round(h_6m, 2),
                            "Vol_Spike_x": v_rat,
                            "Turnover_Cr": round(t_over / 1_00_00_000, 2),
                            "News Sentiment": "⚪ Neutral",
                        } if ok_cond else None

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
                st.success(f"अटी पूर्ण करणारे {len(df_res)} स्टॉक्स सापडले.")
                st.dataframe(df_res, use_container_width=True)
            else:
                st.info("सध्याच्या पॅरामीटर्सनुसार कोणताही स्टॉक जुळला नाही.")
        
