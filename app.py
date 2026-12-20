# -*- coding: utf-8 -*-
import os
import io
import time
import math
import json
import zipfile
import requests
import pandas as pd
import numpy as np
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timedelta, date
import streamlit as st

# ---------------------------------------------------------------------------
# 1. PAGE CONFIG & COMPACT MOBILE-FRIENDLY CSS
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="भारत मार्केट — SMF + MTF Order Block Screener",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown("""
<style>
    .block-container { padding-top: 1.2rem; padding-bottom: 2rem; max-width: 100%; }
    h1 { font-size: 1.25rem !important; margin-bottom: 0.3rem !important; }
    h2 { font-size: 1.05rem !important; margin-bottom: 0.3rem !important; }
    h3 { font-size: 0.95rem !important; margin-bottom: 0.25rem !important; }
    p, li, label, .stCaption { font-size: 0.85rem !important; }
    div[data-testid="stRadio"] > div { gap: 0.35rem; }
    div[data-testid="stRadio"] label {
        background: rgba(255,255,255,0.03);
        padding: 0.45rem 0.7rem;
        border-radius: 6px;
        border: 1px solid rgba(128,128,128,0.2);
        width: 100%;
    }
    .stButton > button {
        width: 100%;
        border-radius: 6px;
        font-weight: 600;
        font-size: 0.88rem;
    }
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 2. OPTIONAL FYERS SDK IMPORT
# ---------------------------------------------------------------------------
try:
    from fyers_apiv3 import fyersModel
    FYERS_SDK_AVAILABLE = True
except Exception:
    FYERS_SDK_AVAILABLE = False

# ---------------------------------------------------------------------------
# 3. CONSTANTS & DEFAULT SETTINGS
# ---------------------------------------------------------------------------
IST_OFFSET = timedelta(hours=5, minutes=30)

def now_ist():
    return datetime.utcnow() + IST_OFFSET

def today_str():
    return now_ist().strftime("%Y-%m-%d")

DEFAULT_CLIENT_ID = st.secrets.get("FYERS_CLIENT_ID", "") if hasattr(st, "secrets") else ""
DEFAULT_SECRET_KEY = st.secrets.get("FYERS_SECRET_KEY", "") if hasattr(st, "secrets") else ""
DEFAULT_REDIRECT_URI = st.secrets.get("FYERS_REDIRECT_URI", "https://trade.fyers.in/api-login/redirect-uri/index.html") if hasattr(st, "secrets") else "https://trade.fyers.in/api-login/redirect-uri/index.html"
DEFAULT_ACCESS_TOKEN = st.secrets.get("FYERS_ACCESS_TOKEN", "") if hasattr(st, "secrets") else ""
DEFAULT_TG_TOKEN = st.secrets.get("TELEGRAM_BOT_TOKEN", "") if hasattr(st, "secrets") else ""
DEFAULT_TG_CHAT_ID = st.secrets.get("TELEGRAM_CHAT_ID", "") if hasattr(st, "secrets") else ""

HEADERS_NSE = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}

# ---------------------------------------------------------------------------
# 4. SESSION STATE INITIALIZATION
# ---------------------------------------------------------------------------
for key, val in {
    "fyers_client_id": DEFAULT_CLIENT_ID,
    "fyers_secret_key": DEFAULT_SECRET_KEY,
    "fyers_redirect_uri": DEFAULT_REDIRECT_URI,
    "fyers_access_token": DEFAULT_ACCESS_TOKEN,
    "fyers_auth_url": "",
    "tg_bot_token": DEFAULT_TG_TOKEN,
    "tg_chat_id": DEFAULT_TG_CHAT_ID,
    "last_index_alert_key": "",
    "last_post_alert_key": "",
}.items():
    if key not in st.session_state:
        st.session_state[key] = val

# ---------------------------------------------------------------------------
# 5. FYERS OAUTH LOGIN HELPERS
# ---------------------------------------------------------------------------
def extract_auth_code(raw_input: str) -> str:
    txt = (raw_input or "").strip()
    if not txt:
        return ""
    if "auth_code=" in txt:
        try:
            parsed = urlparse(txt)
            qs = parse_qs(parsed.query)
            if "auth_code" in qs and qs["auth_code"]:
                return qs["auth_code"][0].strip()
        except Exception:
            pass
        # Fallback string split
        part = txt.split("auth_code=", 1)[1]
        return part.split("&", 1)[0].strip()
    return txt

def generate_fyers_login_url(client_id: str, secret_key: str, redirect_uri: str) -> str:
    if not FYERS_SDK_AVAILABLE:
        return ""
    session = fyersModel.SessionModel(
        client_id=client_id.strip(),
        secret_key=secret_key.strip(),
        redirect_uri=redirect_uri.strip(),
        response_type="code",
        grant_type="authorization_code",
    )
    return session.generate_authcode()

def exchange_auth_code_for_token(client_id: str, secret_key: str, redirect_uri: str, auth_code: str):
    if not FYERS_SDK_AVAILABLE:
        return None, "fyers_apiv3 इन्स्टॉल नाही."
    session = fyersModel.SessionModel(
        client_id=client_id.strip(),
        secret_key=secret_key.strip(),
        redirect_uri=redirect_uri.strip(),
        response_type="code",
        grant_type="authorization_code",
    )
    session.set_token(auth_code.strip())
    resp = session.generate_token()
    if isinstance(resp, dict) and resp.get("s") == "ok" and resp.get("access_token"):
        return resp["access_token"], "OK"
    return None, str(resp)

# ---------------------------------------------------------------------------
# 6. TELEGRAM HELPER
# ---------------------------------------------------------------------------
def send_telegram_message(text: str, bot_token: str = "", chat_id: str = "") -> bool:
    token = (bot_token or st.session_state.get("tg_bot_token", "")).strip()
    cid = (chat_id or st.session_state.get("tg_chat_id", "")).strip()
    if not token or not cid:
        return False
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {"chat_id": cid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception:
        return False

# ---------------------------------------------------------------------------
# 7. LOAD UNIVERSE (NIFTY 500 & F&O)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600)
def load_local_symbol_list(filenames):
    symbols = set()
    for fname in filenames:
        if os.path.exists(fname):
            try:
                df = pd.read_csv(fname)
                df.columns = [str(c).strip().lower() for c in df.columns]
                sym_col = next((c for c in ["symbol", "ticker", "stock", "nse_symbol"] if c in df.columns), df.columns[0])
                for raw in df[sym_col].dropna().astype(str):
                    s = raw.strip().upper().replace("NSE:", "").replace("-EQ", "")
                    if s and (s.isalnum() or "&" in s or "-" in s):
                        symbols.add(s)
            except Exception:
                pass
    return sorted(symbols)

def clean_symbol_to_fyers(sym: str) -> str:
    s = str(sym).strip().upper().replace("NSE:", "").replace("-EQ", "")
    return f"NSE:{s}-EQ"

def get_universes():
    n500 = load_local_symbol_list(["nifty500_stocks.csv", "nifty500.csv", "ind_nifty500list.csv"])
    fno = load_local_symbol_list(["fno_stocks.csv", "fno.csv"])
    if not n500:
        n500 = [
            "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "BHARTIARTL", "ITC", "SBIN",
            "LT", "AXISBANK", "KOTAKBANK", "BAJFINANCE", "MARUTI", "SUNPHARMA", "TITAN",
            "M&M", "TATAMOTORS", "NTPC", "POWERGRID", "ULTRATECH", "ADANIENT", "ADANIPORTS",
            "TATASTEEL", "JSWSTEEL", "HINDALCO", "COALINDIA", "HCLTECH", "WIPRO", "TECHM",
            "ONGC", "BPCL", "IOC", "GRASIM", "CIPLA", "DRREDDY", "DIVISLAB", "APOLLOHOSP",
            "EICHERMOT", "HEROMOTOCO", "BAJAJ-AUTO", "INDUSINDBK", "TRENT", "BEL", "HAL",
            "SIEMENS", "ABB", "DLF", "CHOLAFIN", "TVSMOTOR", "VEDL", "ZOMATO", "JIOFIN",
            "PERSISTENT", "COFORGE", "MPHASIS", "LTIM", "ALKEM", "GLENMARK", "LUPIN", "TORNTPHARM",
            "AUROPHARMA", "ZYDUSLIFE", "LAURUSLABS", "DIXON", "POLYCAB", "KEI", "CUMMINSIND",
            "THERMAX", "APARINDS", "SUZLON", "TATAPOWER", "NHPC", "PFC", "RECLTD", "IRFC",
            "MAZDOCK", "COCHINSHIP", "BDL", "BHEL", "INDHOTEL", "OBEROLRLTY", "GODREJPROP",
            "PRESTIGE", "LODHA", "FEDERALBNK", "IDFCFIRSTB", "BANDHANBNK", "AUBANK", "CAMS",
            "ANGELONE", "BSE", "MCX", "CDSL", "KFINTECH", "TATAELXSI", "KPITTECH", "SONACOMS"
        ]
    n500_set = set(n500)
    fno_set = set(fno)
    n500_non_fno = sorted(list(n500_set - fno_set)) if fno_set else sorted(list(n500_set))
    return sorted(list(n500_set)), sorted(list(fno_set)), n500_non_fno

# ---------------------------------------------------------------------------
# 8. FYERS CLIENT & RATE-LIMIT SAFE HISTORY FETCHER
# ---------------------------------------------------------------------------
def get_fyers_client():
    cid = st.session_state.get("fyers_client_id", "").strip()
    token = st.session_state.get("fyers_access_token", "").strip()
    if not FYERS_SDK_AVAILABLE or not cid or not token:
        return None
    try:
        return fyersModel.FyersModel(client_id=cid, token=token, is_async=False, log_path="")
    except Exception:
        return None

def fetch_fyers_history_df(fyers, symbol: str, resolution: str = "D", days_back: int = 120) -> pd.DataFrame:
    if fyers is None:
        return pd.DataFrame()
    f_sym = symbol if ":" in symbol else clean_symbol_to_fyers(symbol)
    range_to = now_ist()
    range_from = range_to - timedelta(days=days_back)
    data = {
        "symbol": f_sym,
        "resolution": resolution,
        "date_format": "1",
        "range_from": range_from.strftime("%Y-%m-%d"),
        "range_to": range_to.strftime("%Y-%m-%d"),
        "cont_flag": "1",
    }
    try:
        resp = fyers.history(data=data)
        if not isinstance(resp, dict) or resp.get("s") != "ok" or not resp.get("candles"):
            return pd.DataFrame()
        df = pd.DataFrame(resp["candles"], columns=["ts", "open", "high", "low", "close", "volume"])
        df["dt"] = pd.to_datetime(df["ts"], unit="s") + IST_OFFSET
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna().reset_index(drop=True)
        return df
    except Exception:
        return pd.DataFrame()

# ---------------------------------------------------------------------------
# 9. TECHNICAL INDICATORS & CANDLESTICK PATTERNS
# ---------------------------------------------------------------------------
def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def compute_ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()

def compute_sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window=window).mean()

def compute_vwap(df: pd.DataFrame) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    cum_vol = df["volume"].cumsum().replace(0, np.nan)
    return (tp * df["volume"]).cumsum() / cum_vol

def detect_bullish_candle(df: pd.DataFrame) -> str:
    if len(df) < 2:
        return "None"
    c = df.iloc[-1]
    p = df.iloc[-2]
    body = abs(c["close"] - c["open"])
    rng = max(c["high"] - c["low"], 1e-6)
    lower_wick = min(c["open"], c["close"]) - c["low"]
    upper_wick = c["high"] - max(c["open"], c["close"])

    if c["close"] > c["open"] and p["close"] < p["open"] and c["close"] >= p["open"] and c["open"] <= p["close"]:
        return "Bullish Engulfing"
    if lower_wick >= 2.0 * max(body, 0.01 * c["close"]) and upper_wick <= 0.35 * rng and c["close"] >= c["open"]:
        return "Bullish Hammer"
    if c["close"] > c["open"] and (body / rng) >= 0.65:
        return "Strong Bullish"
    if c["close"] > c["open"] and c["close"] > p["close"]:
        return "Bullish Continuation"
    return "None"

def detect_bearish_candle(df: pd.DataFrame) -> str:
    if len(df) < 2:
        return "None"
    c = df.iloc[-1]
    p = df.iloc[-2]
    body = abs(c["close"] - c["open"])
    rng = max(c["high"] - c["low"], 1e-6)
    upper_wick = c["high"] - max(c["open"], c["close"])
    lower_wick = min(c["open"], c["close"]) - c["low"]

    if c["close"] < c["open"] and p["close"] > p["open"] and c["close"] <= p["open"] and c["open"] >= p["close"]:
        return "Bearish Engulfing"
    if upper_wick >= 2.0 * max(body, 0.01 * c["close"]) and lower_wick <= 0.35 * rng and c["close"] <= c["open"]:
        return "Shooting Star"
    if c["close"] < c["open"] and (body / rng) >= 0.65:
        return "Strong Bearish"
    return "None"

# ---------------------------------------------------------------------------
# 10. NSE POST-MARKET DELIVERY CSV AUTO-FETCHER
# ---------------------------------------------------------------------------
def fetch_nse_delivery_csv(target_date: date):
    d_str = target_date.strftime("%d%m%Y")
    urls = [
        f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d_str}.csv",
        f"https://archives.nseindia.com/products/content/sec_bhavdata_full_{d_str}.csv",
    ]
    session = requests.Session()
    try:
        session.get("https://www.nseindia.com", headers=HEADERS_NSE, timeout=6)
    except Exception:
        pass
    for url in urls:
        try:
            r = session.get(url, headers=HEADERS_NSE, timeout=12)
            if r.status_code == 200 and len(r.content) > 500:
                df = pd.read_csv(io.BytesIO(r.content))
                return df, f"NSE CSV ({target_date.strftime('%d-%b-%Y')})"
        except Exception:
            continue
    return pd.DataFrame(), "Not Found"

def normalize_nse_csv(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    df = df.copy()
    df.columns = [str(c).strip().upper() for c in df.columns]

    if "SERIES" in df.columns:
        df["SERIES"] = df["SERIES"].astype(str).str.strip().str.upper()
        df = df[df["SERIES"] == "EQ"]

    sym_col = next((c for c in ["SYMBOL", "TICKER", "STOCK"] if c in df.columns), df.columns[0])
    deliv_col = next((c for c in ["DELIV_PER", "DELIVERY %", "DELIV_PCT", "DELIVERY_PCT"] if c in df.columns), None)
    vol_col = next((c for c in ["TTL_TRD_QNTY", "TOTTRDQTY", "VOLUME", "QTY"] if c in df.columns), None)
    close_col = next((c for c in ["CLOSE_PRICE", "CLOSE", "LTP"] if c in df.columns), None)
    prev_col = next((c for c in ["PREV_CLOSE", "PREVCLOSE"] if c in df.columns), None)
    turn_col = next((c for c in ["TURNOVER_LACS", "TOTTRDVAL", "TURNOVER"] if c in df.columns), None)

    out = pd.DataFrame()
    out["symbol"] = df[sym_col].astype(str).str.strip().str.upper().str.replace("NSE:", "", regex=False).str.replace("-EQ", "", regex=False)
    out["close"] = pd.to_numeric(df[close_col], errors="coerce") if close_col else np.nan
    out["prev_close"] = pd.to_numeric(df[prev_col], errors="coerce") if prev_col else np.nan
    out["volume"] = pd.to_numeric(df[vol_col], errors="coerce") if vol_col else 0.0
    out["deliv_pct"] = pd.to_numeric(df[deliv_col], errors="coerce") if deliv_col else 0.0
    if turn_col:
        tv = pd.to_numeric(df[turn_col], errors="coerce").fillna(0)
        out["turnover_cr"] = tv / 100.0 if "LACS" in turn_col else tv / 1e7
    else:
        out["turnover_cr"] = (out["close"].fillna(0) * out["volume"].fillna(0)) / 1e7

    out["chg_pct"] = np.where(
        out["prev_close"].notna() & (out["prev_close"] > 0),
        ((out["close"] - out["prev_close"]) / out["prev_close"]) * 100.0,
        0.0,
    )
    out = out.dropna(subset=["symbol"]).drop_duplicates(subset=["symbol"]).reset_index(drop=True)
    return out

# ---------------------------------------------------------------------------
# 11. GLOBAL MARKETS (LIGHTWEIGHT YAHOO QUOTE)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=300)
def fetch_global_markets():
    items = [
        ("Dow Jones", "US Equity", "^DJI"),
        ("Nasdaq", "US Tech", "^IXIC"),
        ("GIFT / Nifty", "India", "^NSEI"),
        ("Nikkei 225", "Asia", "^N225"),
        ("Gold", "Commodity", "GC=F"),
        ("Crude Oil", "Commodity", "CL=F"),
    ]
    rows = []
    for name, cat, sym in items:
        ltp, chg, chg_pct = 0.0, 0.0, 0.0
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=2d"
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
            if r.status_code == 200:
                meta = r.json()["chart"]["result"][0]["meta"]
                ltp = float(meta.get("regularMarketPrice", 0))
                prev = float(meta.get("chartPreviousClose", meta.get("previousClose", ltp)))
                chg = ltp - prev
                chg_pct = (chg / prev * 100.0) if prev else 0.0
        except Exception:
            pass
        rows.append({
            "Market": name,
            "Category": cat,
            "LTP": round(ltp, 2),
            "Change": round(chg, 2),
            "Change %": round(chg_pct, 2),
        })
    return pd.DataFrame(rows)

# ---------------------------------------------------------------------------
# 12. HEADER & SETTINGS (WITH FULL FYERS OAUTH LOGIN LINK)
# ---------------------------------------------------------------------------
st.title("📊 भारत मार्केट — SMF + MTF Order Block Screener")

fyers = get_fyers_client()
if fyers is not None:
    st.success(f"✅ आजचा ({today_str()}) Fyers Access Token सक्रिय आहे!")
else:
    st.warning("⚠️ Fyers Access Token सेट नाही. खालील Settings मध्ये जाऊन लॉगिन लिंक तयार करा किंवा Access Token पेस्ट करा.")

with st.expander("🔑 Fyers Daily Auto-Login & API Settings"):
    c1, c2 = st.columns(2)
    with c1:
        st.session_state["fyers_client_id"] = st.text_input("Fyers Client ID", value=st.session_state["fyers_client_id"])
        st.session_state["fyers_secret_key"] = st.text_input("Fyers Secret Key", value=st.session_state["fyers_secret_key"], type="password")
    with c2:
        st.session_state["fyers_redirect_uri"] = st.text_input("Redirect URI", value=st.session_state["fyers_redirect_uri"])
        st.session_state["fyers_access_token"] = st.text_input("Access Token (Auto किंवा Manual)", value=st.session_state["fyers_access_token"], type="password")

    st.markdown("---")
    st.caption("🔐 **Fyers Daily Login (Link जनरेट करून Access Token मिळवा):**")
    if st.button("🔗 Fyers Login Link तयार करा"):
        cid = st.session_state["fyers_client_id"].strip()
        sec = st.session_state["fyers_secret_key"].strip()
        ruri = st.session_state["fyers_redirect_uri"].strip()
        if not cid or not sec or not ruri:
            st.error("कृपया आधी Client ID, Secret Key आणि Redirect URI भरा.")
        elif not FYERS_SDK_AVAILABLE:
            st.error("`fyers-apiv3` लायब्ररी इन्स्टॉल नाही. `requirements.txt` तपासा.")
        else:
            try:
                auth_url = generate_fyers_login_url(cid, sec, ruri)
                st.session_state["fyers_auth_url"] = auth_url
            except Exception as e:
                st.error(f"Login Link तयार करताना एरर: {e}")

    if st.session_state.get("fyers_auth_url"):
        st.markdown(f"👉 **[येथे क्लिक करून Fyers मध्ये लॉगिन करा]({st.session_state['fyers_auth_url']})**")
        st.code(st.session_state["fyers_auth_url"], language=None)

    raw_auth_input = st.text_input(
        "लॉगिननंतर मिळालेली Redirect URL किंवा auth_code येथे पेस्ट करा:",
        placeholder="https://.../?auth_code=XXXX या फक्त XXXX",
    )
    if st.button("✅ Auth Code वरून Access Token जनरेट करा"):
        code_val = extract_auth_code(raw_auth_input)
        cid = st.session_state["fyers_client_id"].strip()
        sec = st.session_state["fyers_secret_key"].strip()
        ruri = st.session_state["fyers_redirect_uri"].strip()
        if not code_val:
            st.error("कृपया वैध Redirect URL किंवा auth_code पेस्ट करा.")
        elif not cid or not sec or not ruri:
            st.error("कृपया Client ID, Secret Key आणि Redirect URI भरा.")
        else:
            tok, msg = exchange_auth_code_for_token(cid, sec, ruri, code_val)
            if tok:
                st.session_state["fyers_access_token"] = tok
                st.success("✅ Access Token यशस्वीरित्या जनरेट व सेव्ह झाला!")
                st.rerun()
            else:
                st.error(f"Token जनरेट करताना एरर: {msg}")

with st.expander("📲 Telegram & Mobile Notification Settings"):
    t1, t2 = st.columns(2)
    with t1:
        st.session_state["tg_bot_token"] = st.text_input("Telegram Bot Token", value=st.session_state["tg_bot_token"], type="password")
    with t2:
        st.session_state["tg_chat_id"] = st.text_input("Telegram Chat ID", value=st.session_state["tg_chat_id"])
    if st.button("🔔 टेस्ट अलर्ट पाठवा"):
        ok = send_telegram_message(f"✅ <b>भारत मार्केट</b> Telegram कनेक्शन यशस्वी! ({now_ist().strftime('%d-%b %H:%M IST')})")
        st.success("Telegram अलर्ट पाठवला!" if ok else "Telegram सेटिंग्स तपासा.")

st.subheader("🌐 Global Markets Performance (यादी)")
gm_df = fetch_global_markets()
st.dataframe(gm_df, use_container_width=True, hide_index=True)

n500_list, fno_list, n500_non_fno = get_universes()
st.caption(f"Nifty 500: {len(n500_list)} | F&O: {len(fno_list)} | Nifty 500 (F&O वगळून): {len(n500_non_fno)} | Indicator: SMF + MTF Order Block Approx (20, 50, 1.5, 20)")

# ---------------------------------------------------------------------------
# 13. VERTICALLY STACKED TABS (MOBILE FRIENDLY)
# ---------------------------------------------------------------------------
TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (15m Live + Candlestick + Auto Alert)",
    "2️⃣ Live Intraday & Swing Scanner (Fyers RVOL + PDH + VWAP + 20 EMA)",
    "3️⃣ Post-Market Auto NSE CSV — High Delivery Bullish Breakout",
    "4️⃣ Post-Market महत्त्वाच्या बातम्या (Next-Day Stock News)",
]
selected_tab = st.radio("विभाग निवडा:", TAB_OPTIONS, index=1, label_visibility="collapsed")
st.divider()

# ---------------------------------------------------------------------------
# TAB 1: NIFTY & BANKNIFTY 15M LIVE
# ---------------------------------------------------------------------------
if selected_tab == TAB_OPTIONS[0]:
    st.subheader("1️⃣ Nifty & BankNifty (15m Live + Candlestick)")
    send_idx_tg = st.checkbox("📲 15m सिग्नल Telegram वर पाठवा", value=True)
    if st.button("🔍 Nifty & BankNifty तपासा"):
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            rows = []
            for name, sym in [("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]:
                df = fetch_fyers_history_df(fyers, sym, resolution="15", days_back=7)
                if df.empty or len(df) < 25:
                    rows.append({"Index": name, "LTP": 0, "RSI(14)": 0, "EMA20": 0, "Signal": "No Data", "Candle": "-"})
                    continue
                df["rsi"] = compute_rsi(df["close"], 14)
                df["ema20"] = compute_ema(df["close"], 20)
                last = df.iloc[-1]
                bull_c = detect_bullish_candle(df)
                bear_c = detect_bearish_candle(df)
                signal = "Neutral"
                if last["close"] > last["ema20"] and last["rsi"] > 52 and bull_c != "None":
                    signal = "Bullish"
                elif last["close"] < last["ema20"] and last["rsi"] < 48 and bear_c != "None":
                    signal = "Bearish"
                rows.append({
                    "Index": name,
                    "LTP": round(last["close"], 2),
                    "RSI(14)": round(last["rsi"], 2),
                    "EMA20": round(last["ema20"], 2),
                    "Signal": signal,
                    "Candle": bull_c if signal == "Bullish" else (bear_c if signal == "Bearish" else "-"),
                })
            res_df = pd.DataFrame(rows)
            st.dataframe(res_df, use_container_width=True, hide_index=True)
            if send_idx_tg and not res_df.empty:
                msg = f"<b>📊 भारत मार्केट 15m Index Update ({now_ist().strftime('%H:%M')})</b>\n"
                for _, r in res_df.iterrows():
                    msg += f"\n• <b>{r['Index']}</b>: {r['LTP']} | {r['Signal']} | RSI: {r['RSI(14)']} | {r['Candle']}"
                send_telegram_message(msg)

# ---------------------------------------------------------------------------
# TAB 2: LIVE FYERS SCANNER (RVOL + PDH + VWAP + 20 EMA)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[1]:
    st.subheader("2️⃣ Live Intraday & Swing Scanner (Fyers API)")
    st.caption("मार्केट सुरू असताना Delivery % मिळत नाही; म्हणून येथे RVOL (Relative Volume), PDH Breakout, VWAP, 20 EMA आणि RSI वापरले आहे.")

    mode = st.selectbox("स्कॅन प्रकार निवडा:", ["Intraday (15m: RVOL + VWAP + PDH/EMA)", "Swing (1D: Breakout + RSI + 20 SMA)"])
    universe_choice = st.selectbox("स्टॉक यादी:", ["Nifty 500 (F&O वगळून)", "फक्त F&O स्टॉक्स", "संपूर्ण Nifty 500"])
    max_scan = st.slider("किती स्टॉक्स स्कॅन करायचे (API Limit साठी सुरक्षित):", 20, 150, 60, step=10)

    c1, c2 = st.columns(2)
    with c1:
        min_rvol = st.slider("Min Volume Mult (RVOL x)", 0.8, 4.0, 1.3, 0.1)
        min_rsi = st.slider("Min RSI (14)", 40.0, 70.0, 50.0, 1.0)
    with c2:
        min_chg = st.slider("Min Day Change %", -2.0, 5.0, 0.5, 0.25)
        max_chg = st.slider("Max Day Change %", 2.0, 15.0, 8.0, 0.5)

    use_vwap = st.checkbox("Price > VWAP (किंवा 20 EMA)", value=True)
    use_pdh = st.checkbox("PDH / 15-Day High Breakout अनिवार्य", value=False)
    use_candle = st.checkbox("Bullish Candlestick Confirmation अनिवार्य", value=False)
    send_t2_tg = st.checkbox("📲 मिळालेले स्टॉक्स Telegram वर पाठवा", value=True)

    if st.button("🚀 Fyers API ने स्टॉक्स स्कॅन करा"):
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            src_list = n500_non_fno if "वगळून" in universe_choice else (fno_list if "F&O" in universe_choice else n500_list)
            scan_list = src_list[:max_scan]
            progress = st.progress(0)
            status = st.empty()
            results = []

            is_intraday = mode.startswith("Intraday")
            for idx, sym in enumerate(scan_list):
                status.text(f"स्कॅनिंग {idx+1}/{len(scan_list)}: {sym}")
                progress.progress((idx + 1) / max(len(scan_list), 1))
                time.sleep(0.18)

                res = "15" if is_intraday else "D"
                days = 10 if is_intraday else 90
                df = fetch_fyers_history_df(fyers, sym, resolution=res, days_back=days)
                if df.empty or len(df) < 25:
                    continue

                df["rsi"] = compute_rsi(df["close"], 14)
                df["ema20"] = compute_ema(df["close"], 20)
                df["sma20"] = compute_sma(df["close"], 20)
                last = df.iloc[-1]
                prev = df.iloc[-2]

                if is_intraday:
                    last_day = last["dt"].date()
                    today_df = df[df["dt"].dt.date == last_day].copy()
                    prev_df = df[df["dt"].dt.date < last_day]
                    if today_df.empty or prev_df.empty:
                        continue
                    prev_close = prev_df.iloc[-1]["close"]
                    pdh = prev_df[prev_df["dt"].dt.date == prev_df.iloc[-1]["dt"].date()]["high"].max()
                    vwap_val = compute_vwap(today_df).iloc[-1]
                    chg_pct = ((last["close"] - prev_close) / prev_close) * 100.0 if prev_close else 0.0
                    avg_vol = df["volume"].iloc[-21:-1].mean()
                    rvol = (last["volume"] / avg_vol) if avg_vol > 0 else 0.0
                    is_breakout = last["close"] >= pdh
                    cond_vwap = (last["close"] > vwap_val) or (last["close"] > last["ema20"])
                else:
                    chg_pct = ((last["close"] - prev["close"]) / prev["close"]) * 100.0 if prev["close"] else 0.0
                    avg_vol = df["volume"].iloc[-21:-1].mean()
                    rvol = (last["volume"] / avg_vol) if avg_vol > 0 else 0.0
                    high_15d = df["high"].iloc[-16:-1].max()
                    is_breakout = last["close"] >= high_15d
                    cond_vwap = last["close"] > last["sma20"]

                candle = detect_bullish_candle(df)
                if not (min_chg <= chg_pct <= max_chg):
                    continue
                if last["rsi"] < min_rsi:
                    continue
                if rvol < min_rvol:
                    continue
                if use_vwap and not cond_vwap:
                    continue
                if use_pdh and not is_breakout:
                    continue
                if use_candle and candle == "None":
                    continue

                results.append({
                    "Sentiment": "🟢 Bullish",
                    "Stock": sym,
                    "Tag": "Intraday" if is_intraday else "Swing",
                    "LTP": round(last["close"], 2),
                    "Chg %": round(chg_pct, 2),
                    "RVOL (x)": round(rvol, 2),
                    "RSI (14)": round(last["rsi"], 2),
                    "Breakout": "Yes" if is_breakout else "No",
                    "Candle": candle,
                })

            progress.empty()
            status.empty()
            if results:
                out_df = pd.DataFrame(results).sort_values(by=["RVOL (x)", "RSI (14)"], ascending=False)
                st.success(f"✅ {len(out_df)} स्टॉक्स सापडले!")
                st.dataframe(out_df, use_container_width=True, hide_index=True)
                if send_t2_tg:
                    msg = f"<b>🚀 भारत मार्केट ({mode.split()[0]}) स्टॉक्स ({len(out_df)})</b>\n"
                    for _, r in out_df.head(10).iterrows():
                        msg += f"\n• <b>{r['Stock']}</b>: ₹{r['LTP']} ({r['Chg %']:+.2f}%) | RVOL:{r['RVOL (x)']}x | RSI:{r['RSI (14)']}"
                    send_telegram_message(msg)
            else:
                st.info("निवडलेल्या अटींनुसार स्टॉक जुळला नाही. `Min Volume Mult` (1.0x वर), `RSI` (45 वर) किंवा `Breakout अनिवार्य` अनचेक करून पुन्हा तपासा.")

# ---------------------------------------------------------------------------
# TAB 3: POST-MARKET AUTO NSE CSV + NIFTY 500 FILTER + FYERS 1D CONFIRMATION
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("3️⃣ Post-Market Auto NSE CSV — High Delivery Bullish Breakout")
    st.caption("सुधारित लॉजिक: NSE CSV मधून फक्त EQ आणि Nifty 500 स्टॉक्सच निवडले जातात (2803 मधून अनावश्यक SME/ETF काढले जातात).")

    target_dt = st.date_input("NSE CSV तारीख", value=now_ist().date())
    c1, c2 = st.columns(2)
    with c1:
        min_deliv = st.slider("Min Delivery %", 20.0, 80.0, 40.0, 1.0)
        min_rsi_t3 = st.slider("Min RSI (14)", 40.0, 70.0, 50.0, 1.0)
    with c2:
        min_vol_mult_t3 = st.slider("Min Volume Mult (x)", 0.8, 4.0, 1.2, 0.1)
        min_turnover = st.slider("Min Turnover (₹ Cr)", 0.0, 100.0, 10.0, 5.0)

    only_n500 = st.checkbox("फक्त Nifty 500 स्टॉक्सच फिल्टर करा (शिफारस केलेले)", value=True)
    use_fyers_confirm = st.checkbox("Fyers 1D वरून RSI + 15-Day Breakout तपासा", value=True)
    must_breakout = st.checkbox("15-Day Breakout अनिवार्य", value=False)
    must_bull_candle = st.checkbox("Bullish Candle अनिवार्य", value=False)
    send_t3_tg = st.checkbox("📲 Post-Market NSE High Delivery स्टॉक्सचा Telegram अलर्ट पाठवा", value=True)

    uploaded_csv = st.file_uploader("Uploaded CSV ला प्राधान्य दिले जाईल (NSE Bhavcopy / Delivery CSV)", type=["csv"])

    if st.button("📥 NSE CSV Auto-Fetch करून स्टॉक्स स्कॅन करा"):
        raw_df = pd.DataFrame()
        source_label = ""
        if uploaded_csv is not None:
            try:
                raw_df = pd.read_csv(uploaded_csv)
                source_label = f"Uploaded CSV ({uploaded_csv.name})"
            except Exception as e:
                st.error(f"CSV वाचताना एरर: {e}")
        else:
            for back in range(6):
                d_try = target_dt - timedelta(days=back)
                raw_df, source_label = fetch_nse_delivery_csv(d_try)
                if not raw_df.empty:
                    break

        if raw_df.empty:
            st.error("NSE CSV ऑटो-फेच होऊ शकली नाही. कृपया वर NSE Bhavcopy CSV अपलोड करा.")
        else:
            df_norm = normalize_nse_csv(raw_df)
            total_csv_eq = len(df_norm)

            if only_n500 and n500_list:
                n500_set = set(n500_list)
                df_norm = df_norm[df_norm["symbol"].isin(n500_set)].copy()

            df_cand = df_norm[
                (df_norm["deliv_pct"] >= min_deliv)
                & (df_norm["turnover_cr"] >= min_turnover)
                & (df_norm["chg_pct"] >= 0.0)
            ].sort_values(by=["deliv_pct", "turnover_cr"], ascending=False).head(60)

            st.caption(f"Source: {source_label} | EQ Stocks: {total_csv_eq} | Filtered Candidates: {len(df_cand)}")

            results = []
            if use_fyers_confirm and fyers is not None and not df_cand.empty:
                prog = st.progress(0)
                stat = st.empty()
                for idx, (_, row) in enumerate(df_cand.iterrows()):
                    sym = row["symbol"]
                    stat.text(f"Fyers 1D तपासत आहे ({idx+1}/{len(df_cand)}): {sym}")
                    prog.progress((idx + 1) / max(len(df_cand), 1))
                    time.sleep(0.18)

                    hist = fetch_fyers_history_df(fyers, sym, resolution="D", days_back=60)
                    if hist.empty or len(hist) < 20:
                        continue
                    hist["rsi"] = compute_rsi(hist["close"], 14)
                    hist["sma20"] = compute_sma(hist["close"], 20)
                    last = hist.iloc[-1]
                    avg_vol = hist["volume"].iloc[-21:-1].mean()
                    vol_mult = (last["volume"] / avg_vol) if avg_vol > 0 else 1.0
                    high_15d = hist["high"].iloc[-16:-1].max()
                    is_bo = last["close"] >= high_15d
                    candle = detect_bullish_candle(hist)

                    if last["rsi"] < min_rsi_t3:
                        continue
                    if vol_mult < min_vol_mult_t3:
                        continue
                    if must_breakout and not is_bo:
                        continue
                    if must_bull_candle and candle == "None":
                        continue

                    results.append({
                        "Sentiment": "🟢 Bullish",
                        "Stock": sym,
                        "Close": round(row["close"], 2),
                        "Chg %": round(row["chg_pct"], 2),
                        "Delivery %": round(row["deliv_pct"], 2),
                        "Turnover (Cr)": round(row["turnover_cr"], 2),
                        "Vol Mult (x)": round(vol_mult, 2),
                        "RSI (14)": round(last["rsi"], 2),
                        "15D Breakout": "Yes" if is_bo else "No",
                        "Candle": candle,
                    })
                prog.empty()
                stat.empty()
            else:
                for _, row in df_cand.iterrows():
                    results.append({
                        "Sentiment": "🟢 Bullish",
                        "Stock": row["symbol"],
                        "Close": round(row["close"], 2),
                        "Chg %": round(row["chg_pct"], 2),
                        "Delivery %": round(row["deliv_pct"], 2),
                        "Turnover (Cr)": round(row["turnover_cr"], 2),
                        "Vol Mult (x)": "-",
                        "RSI (14)": "-",
                        "15D Breakout": "-",
                        "Candle": "-",
                    })

            if results:
                out_df = pd.DataFrame(results).sort_values(by="Delivery %", ascending=False)
                st.success(f"✅ {len(out_df)} स्टॉक्स सापडले!")
                st.dataframe(out_df, use_container_width=True, hide_index=True)
                if send_t3_tg:
                    msg = f"<b>📥 भारत मार्केट Post-Market High Delivery ({len(out_df)})</b>\n"
                    for _, r in out_df.head(10).iterrows():
                        msg += f"\n• <b>{r['Stock']}</b>: ₹{r['Close']} ({r['Chg %']:+.2f}%) | Deliv:{r['Delivery %']}% | Vol:{r['Vol Mult (x)']}x"
                    send_telegram_message(msg)
            else:
                st.info("निवडलेल्या अटींनुसार कोणताही स्टॉक जुळला नाही. `Min Delivery %` (35%), `Min Vol Mult` (1.0x) किंवा `Breakout अनिवार्य` अनचेक करून पुन्हा तपासा.")

# ---------------------------------------------------------------------------
# TAB 4: POST-MARKET NEWS
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[3]:
    st.subheader("4️⃣ Post-Market महत्त्वाच्या बातम्या (Next-Day Stock News)")
    if st.button("📰 ताज्या मार्केट बातम्या आणा"):
        try:
            url = "https://news.google.com/rss/search?q=NSE+BSE+Indian+stock+market+news&hl=en-IN&gl=IN&ceid=IN:en"
            r = requests.get(url, timeout=10)
            if r.status_code == 200:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(r.content)
                items = root.findall(".//item")[:10]
                for it in items:
                    title = it.findtext("title", "")
                    link = it.findtext("link", "")
                    pub = it.findtext("pubDate", "")
                    st.markdown(f"- **[{title}]({link})**  \n  *{pub}*")
            else:
                st.warning("बातम्या लोड झाल्या नाहीत.")
        except Exception as e:
            st.error(f"एरर: {e}")
