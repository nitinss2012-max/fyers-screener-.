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
from concurrent.futures import ThreadPoolExecutor, as_completed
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
    "last_tab2_alert_key": "",
    "last_tab3_alert_key": "",
    "last_tab4_alert_key": "",
    "sent_candle_alerts": set(),
    "tab2_df": pd.DataFrame(),
    "tab3_df": pd.DataFrame(),
    "tab4_df": pd.DataFrame(),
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
            "MAZDOCK", "COCHINSHIP", "BDL", "BHEL", "INDHOTEL", "OBEROIRLTY", "GODREJPROP",
            "PRESTIGE", "LODHA", "FEDERALBNK", "IDFCFIRSTB", "BANDHANBNK", "AUBANK", "CAMS",
            "ANGELONE", "BSE", "MCX", "CDSL", "KFINTECH", "TATAELXSI", "KPITTECH", "SONACOMS"
        ]
    if not fno:
        fno = [
            "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "BHARTIARTL", "ITC", "SBIN",
            "LT", "AXISBANK", "KOTAKBANK", "BAJFINANCE", "MARUTI", "SUNPHARMA", "TITAN",
            "M&M", "TATAMOTORS", "NTPC", "POWERGRID", "ADANIENT", "ADANIPORTS", "TATASTEEL",
            "JSWSTEEL", "HINDALCO", "COALINDIA", "HCLTECH", "WIPRO", "TECHM", "ONGC", "BPCL",
            "CIPLA", "DRREDDY", "DIVISLAB", "APOLLOHOSP", "EICHERMOT", "HEROMOTOCO", "BAJAJ-AUTO",
            "INDUSINDBK", "TRENT", "BEL", "HAL", "SIEMENS", "ABB", "DLF", "CHOLAFIN", "TVSMOTOR",
            "VEDL", "PERSISTENT", "COFORGE", "MPHASIS", "LTIM", "ALKEM", "GLENMARK", "LUPIN",
            "TORNTPHARM", "AUROPHARMA", "ZYDUSLIFE", "DIXON", "POLYCAB", "CUMMINSIND", "TATAPOWER",
            "PFC", "RECLTD", "BHEL", "INDHOTEL", "GODREJPROP", "FEDERALBNK", "IDFCFIRSTB", "AUBANK",
            "MCX", "TATAELXSI", "KPITTECH"
        ]
    n500_set = set(n500)
    fno_set = set(fno)
    n500_non_fno = sorted(list(n500_set - fno_set)) if fno_set else sorted(list(n500_set))
    return sorted(list(n500_set)), sorted(list(fno_set)), n500_non_fno

# ---------------------------------------------------------------------------
# 8. FYERS CLIENT, HISTORY & OPTION CHAIN (CHANGE IN OI)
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

def fetch_fyers_history_df(fyers, symbol: str, resolution: str = "15", days_back: int = 10) -> pd.DataFrame:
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

def get_closed_15m_df(df: pd.DataFrame) -> pd.DataFrame:
    """
    जोवर 15-मिनिटांची कॅण्डल पूर्ण क्लोज होत नाही तोवर तिला वगळून
    फक्त शेवटची पूर्ण क्लोज झालेली कॅण्डल वापरतो.
    """
    if df.empty or len(df) < 2:
        return df
    cur_t = now_ist().replace(tzinfo=None)
    last_dt = df.iloc[-1]["dt"]
    if hasattr(last_dt, "to_pydatetime"):
        last_dt = last_dt.to_pydatetime()
    last_dt = last_dt.replace(tzinfo=None)
    # 15 मिनिटांच्या कॅण्डलची क्लोज वेळ = candle_start + 15 minutes
    if cur_t < (last_dt + timedelta(minutes=15)):
        return df.iloc[:-1].copy().reset_index(drop=True)
    return df.copy().reset_index(drop=True)

def fetch_fyers_option_oi(fyers, sym: str):
    """
    Fyers API optionchain वापरून F&O स्टॉकचा Call Writing (CE OIch),
    Put Writing (PE OIch) आणि फरक कोणत्या साईडला जास्त आहे हे काढतो.
    """
    default_res = {"call_writing": 0, "put_writing": 0, "oi_diff": 0, "oi_side": "Neutral"}
    if fyers is None:
        return default_res
    f_sym = sym if ":" in sym else clean_symbol_to_fyers(sym)
    try:
        resp = fyers.optionchain(data={"symbol": f_sym, "strikecount": 6, "timestamp": ""})
        if not isinstance(resp, dict) or resp.get("s") != "ok":
            return default_res
        chain = resp.get("data", {}).get("optionsChain", [])
        if not chain:
            return default_res
        ce_oich = 0
        pe_oich = 0
        for row in chain:
            otype = str(row.get("option_type", "")).upper()
            oich = row.get("oich", 0)
            try:
                oich = float(oich) if oich is not None else 0.0
            except Exception:
                oich = 0.0
            if otype == "CE":
                ce_oich += max(0.0, oich)
            elif otype == "PE":
                pe_oich += max(0.0, oich)
        diff = pe_oich - ce_oich
        if diff > 0:
            side = f"Put जास्त (+{int(abs(diff)):,})"
        elif diff < 0:
            side = f"Call जास्त (+{int(abs(diff)):,})"
        else:
            side = "समान (Neutral)"
        return {
            "call_writing": int(ce_oich),
            "put_writing": int(pe_oich),
            "oi_diff": int(abs(diff)),
            "oi_side": side,
        }
    except Exception:
        return default_res

# ---------------------------------------------------------------------------
# 9. TECHNICAL INDICATORS, S/R LEVELS & FALSE-BREAKOUT FILTER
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
    if lower_wick >= 2.0 * max(body, 0.002 * c["close"]) and upper_wick <= 0.35 * rng and c["close"] >= c["open"]:
        return "Bullish Hammer"
    if c["close"] > c["open"] and (body / rng) >= 0.65:
        return "Strong Bullish Marubozu"
    if c["close"] > c["open"] and c["close"] > p["high"]:
        return "Bullish Breakout Candle"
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
    if upper_wick >= 2.0 * max(body, 0.002 * c["close"]) and lower_wick <= 0.35 * rng and c["close"] <= c["open"]:
        return "Shooting Star"
    if c["close"] < c["open"] and (body / rng) >= 0.65:
        return "Strong Bearish Marubozu"
    if c["close"] < c["open"] and c["close"] < p["low"]:
        return "Bearish Breakdown Candle"
    return "None"

def get_key_sr_levels(df: pd.DataFrame):
    """
    Previous Day High (PDH), Previous Day Low (PDL), Previous Day Close (PDC),
    आणि आजचा Day Open, Day High, Day Low काढतो.
    """
    if df.empty:
        return {}
    last_day = df.iloc[-1]["dt"].date()
    today_df = df[df["dt"].dt.date == last_day]
    prev_df = df[df["dt"].dt.date < last_day]
    levels = {}
    if not prev_df.empty:
        prev_day = prev_df.iloc[-1]["dt"].date()
        pd_df = prev_df[prev_df["dt"].dt.date == prev_day]
        if not pd_df.empty:
            levels["PDH"] = float(pd_df["high"].max())
            levels["PDL"] = float(pd_df["low"].min())
            levels["PDC"] = float(pd_df.iloc[-1]["close"])
    if not today_df.empty:
        levels["Day Open"] = float(today_df.iloc[0]["open"])
        levels["Day High"] = float(today_df["high"].max())
        levels["Day Low"] = float(today_df["low"].min())
    return levels

def check_sr_candle_validity(candle_row, levels: dict, bull_c: str, bear_c: str, tol_pct: float = 0.004):
    """
    फक्त सपोर्ट किंवा रेजिस्टन्स लेव्हलवर (PDH, PDL, PDC, Day Open, Day High, Day Low)
    बनलेले व्हॅलिड कॅण्डलस्टिक पॅटर्न पकडतो आणि फॉल्स सिग्नल वगळतो:
    - Bullish: सपोर्ट जवळ पॅटर्न बनून कॅण्डल क्लोज सपोर्टच्या वर असावा.
      जर लो सपोर्टच्या खाली गेला पण क्लोज सपोर्टच्या वर राहिला तर ती व्हॅलिड रिकव्हरी/सपोर्ट रिजेक्शन मानतो.
    - Bearish: रेजिस्टन्स जवळ पॅटर्न बनून कॅण्डल क्लोज रेजिस्टन्सच्या खाली असावा.
      जर हाय रेजिस्टन्सच्या वर गेला पण क्लोज रेजिस्टन्सच्या खाली आला तर तो व्हॅलिड रिजेक्शन मानतो.
      जर कॅण्डल लेव्हलच्या विरुद्ध बाजूला क्लोज झाली नाही तर फॉल्स सिग्नल म्हणून वगळतो.
    """
    o = float(candle_row["open"])
    h = float(candle_row["high"])
    l = float(candle_row["low"])
    c = float(candle_row["close"])

    # Bullish check at any key level (Support / Breakout-retest)
    if bull_c != "None":
        for lvl_name, lvl_val in levels.items():
            if lvl_val <= 0:
                continue
            dist_ok = abs(l - lvl_val) / lvl_val <= tol_pct or abs(c - lvl_val) / lvl_val <= tol_pct or (l <= lvl_val <= h)
            if dist_ok:
                # क्लोज लेव्हलच्या वर असावा (फॉल्स ब्रेकडाऊन किंवा सपोर्ट बाऊन्स कन्फर्म)
                if c > lvl_val:
                    return True, "Bullish", bull_c, lvl_name, lvl_val
                # अन्यथा सपोर्ट तोडून खाली क्लोज झाली -> फॉल्स सिग्नल, अवॉइड करा

    # Bearish check at any key level (Resistance / Rejection)
    if bear_c != "None":
        for lvl_name, lvl_val in levels.items():
            if lvl_val <= 0:
                continue
            dist_ok = abs(h - lvl_val) / lvl_val <= tol_pct or abs(c - lvl_val) / lvl_val <= tol_pct or (l <= lvl_val <= h)
            if dist_ok:
                # क्लोज लेव्हलच्या खाली असावा (फॉल्स ब्रेकआउट किंवा रेजिस्टन्स रिजेक्शन कन्फर्म)
                if c < lvl_val:
                    return True, "Bearish", bear_c, lvl_name, lvl_val
                # अन्यथा रेजिस्टन्स तोडून वर क्लोज झाली -> फॉल्स सिग्नल, अवॉइड करा

    return False, "None", "None", "-", 0.0

def calc_sentiment_pct(direction: str, rsi: float, vol_ratio: float, oi_side: str = "Neutral") -> float:
    base = 58.0
    if direction == "Bullish":
        if rsi > 55:
            base += 10.0
        elif rsi > 50:
            base += 5.0
        if vol_ratio >= 1.5:
            base += 12.0
        elif vol_ratio >= 1.2:
            base += 6.0
        if "Put जास्त" in oi_side:
            base += 10.0
    else:
        if rsi < 45:
            base += 10.0
        elif rsi < 50:
            base += 5.0
        if vol_ratio >= 1.5:
            base += 12.0
        elif vol_ratio >= 1.2:
            base += 6.0
        if "Call जास्त" in oi_side:
            base += 10.0
    return min(95.0, round(base, 1))

# ---------------------------------------------------------------------------
# 10. GLOBAL MARKETS (LIGHTWEIGHT YAHOO QUOTE)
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
# 11. FAST PARALLEL SCANNER FOR 15M S/R CANDLESTICK + VOLUME + CHANGE IN OI
# ---------------------------------------------------------------------------
def scan_single_15m(fyers, sym: str, include_oi: bool = False):
    try:
        raw_df = fetch_fyers_history_df(fyers, sym, resolution="15", days_back=8)
        if raw_df.empty or len(raw_df) < 25:
            return None
        df = get_closed_15m_df(raw_df)
        if df.empty or len(df) < 20:
            return None

        df["rsi"] = compute_rsi(df["close"], 14)
        df["ema20"] = compute_ema(df["close"], 20)
        last = df.iloc[-1]
        levels = get_key_sr_levels(df)
        if not levels:
            return None

        bull_c = detect_bullish_candle(df)
        bear_c = detect_bearish_candle(df)
        valid, direction, pattern, lvl_name, lvl_val = check_sr_candle_validity(last, levels, bull_c, bear_c)
        if not valid:
            return None

        vol = int(last["volume"])
        avg_vol = float(df["volume"].iloc[-21:-1].mean()) if len(df) >= 21 else float(df["volume"].mean())
        vol_ratio = (vol / avg_vol) if avg_vol > 0 else 1.0
        rsi_val = float(last["rsi"]) if pd.notna(last["rsi"]) else 50.0

        oi_data = {"call_writing": 0, "put_writing": 0, "oi_diff": 0, "oi_side": "N/A"}
        if include_oi:
            oi_data = fetch_fyers_option_oi(fyers, sym)

        sent_pct = calc_sentiment_pct(direction, rsi_val, vol_ratio, oi_data["oi_side"])
        sent_label = f"🟢 Bullish ({sent_pct}%)" if direction == "Bullish" else f"🔴 Bearish ({sent_pct}%)"
        candle_time = last["dt"].strftime("%H:%M")

        return {
            "Sentiment & %": sent_label,
            "स्टॉक नाव": sym,
            "Call Writing": oi_data["call_writing"] if include_oi else "-",
            "Put Writing": oi_data["put_writing"] if include_oi else "-",
            "फरक कोणत्या साईडला जास्त": oi_data["oi_side"] if include_oi else "-",
            "Pattern": pattern,
            "S/R Level": f"{lvl_name} ({round(lvl_val, 2)})",
            "Close": round(float(last["close"]), 2),
            "Volume": vol,
            "Vol Ratio": round(vol_ratio, 2),
            "Candle Time": candle_time,
            "_direction": direction,
            "_sent_pct": sent_pct,
        }
    except Exception:
        return None

def run_fast_15m_scan(fyers, symbols: list, include_oi: bool = False, max_workers: int = 8):
    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(scan_single_15m, fyers, s, include_oi): s for s in symbols}
        for fut in as_completed(futures):
            res = fut.result()
            if res is not None:
                results.append(res)
    if not results:
        return pd.DataFrame()
    df = pd.DataFrame(results).sort_values(by=["_sent_pct", "Vol Ratio"], ascending=[False, False]).reset_index(drop=True)
    return df

# ---------------------------------------------------------------------------
# 12. TAB 4: F&O DAILY TIMEFRAME TECHNICAL ANALYSIS (3:15 PM - 3:25 PM)
# ---------------------------------------------------------------------------
def analyze_single_fno_daily(fyers, sym: str):
    try:
        df = fetch_fyers_history_df(fyers, sym, resolution="D", days_back=120)
        if df.empty or len(df) < 30:
            return None
        df["rsi"] = compute_rsi(df["close"], 14)
        df["ema20"] = compute_ema(df["close"], 20)
        df["sma20"] = compute_sma(df["close"], 20)
        last = df.iloc[-1]
        prev = df.iloc[-2]

        chg_pct = ((last["close"] - prev["close"]) / prev["close"]) * 100.0 if prev["close"] else 0.0
        avg_vol = float(df["volume"].iloc[-21:-1].mean()) if len(df) >= 21 else float(df["volume"].mean())
        vol_ratio = (float(last["volume"]) / avg_vol) if avg_vol > 0 else 1.0
        high_15d = float(df["high"].iloc[-16:-1].max())
        low_15d = float(df["low"].iloc[-16:-1].min())
        rsi_val = float(last["rsi"]) if pd.notna(last["rsi"]) else 50.0

        bull_c = detect_bullish_candle(df)
        bear_c = detect_bearish_candle(df)

        if last["close"] > last["ema20"] and rsi_val >= 52:
            direction = "Bullish"
            outlook = "उद्या वर जाण्याची शक्यता (Strong Buy Bias)" if last["close"] >= high_15d else "उद्या सकारात्मक (Positive Bias)"
        elif last["close"] < last["ema20"] and rsi_val <= 48:
            direction = "Bearish"
            outlook = "उद्या खाली जाण्याची शक्यता (Weak / Sell Bias)" if last["close"] <= low_15d else "उद्या दबाव राहू शकतो (Negative Bias)"
        else:
            return None

        oi_data = fetch_fyers_option_oi(fyers, sym)
        sent_pct = calc_sentiment_pct(direction, rsi_val, vol_ratio, oi_data["oi_side"])
        sent_label = f"🟢 Bullish ({sent_pct}%)" if direction == "Bullish" else f"🔴 Bearish ({sent_pct}%)"

        return {
            "Sentiment & %": sent_label,
            "स्टॉक नाव": sym,
            "Call Writing": oi_data["call_writing"],
            "Put Writing": oi_data["put_writing"],
            "फरक कोणत्या साईडला जास्त": oi_data["oi_side"],
            "Close": round(float(last["close"]), 2),
            "Chg %": round(chg_pct, 2),
            "Volume": int(last["volume"]),
            "RSI (14)": round(rsi_val, 2),
            "Candle": bull_c if direction == "Bullish" else bear_c,
            "दुसऱ्या दिवसाचा अंदाज": outlook,
            "_sent_pct": sent_pct,
        }
    except Exception:
        return None

def run_fast_fno_daily_scan(fyers, symbols: list, max_workers: int = 8):
    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(analyze_single_fno_daily, fyers, s): s for s in symbols}
        for fut in as_completed(futures):
            res = fut.result()
            if res is not None:
                results.append(res)
    if not results:
        return pd.DataFrame()
    return pd.DataFrame(results).sort_values(by=["_sent_pct", "Chg %"], ascending=[False, False]).reset_index(drop=True)

# ---------------------------------------------------------------------------
# 13. HEADER & SETTINGS (FYERS LOGIN & GLOBAL MARKETS - AS IS)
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
        placeholder="https://.../?auth_code=XXXX किंवा फक्त XXXX",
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
st.caption(f"Nifty 500: {len(n500_list)} | F&O: {len(fno_list)} | Nifty 500 (F&O वगळून): {len(n500_non_fno)}")

# ---------------------------------------------------------------------------
# 14. VERTICALLY STACKED TABS
# ---------------------------------------------------------------------------
TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (15m Live + Candlestick + Auto Alert)",
    "2️⃣ F&O Stocks — 15m S/R Candlestick + Change in OI (Auto Telegram)",
    "3️⃣ Nifty 500 — 15m S/R Candlestick (Auto Telegram)",
    "4️⃣ F&O Daily Technical Analysis (3:15 ते 3:25 PM — Next Day Outlook)",
    "5️⃣ Post-Market महत्त्वाच्या बातम्या (Next-Day Stock News)",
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
                raw_df = fetch_fyers_history_df(fyers, sym, resolution="15", days_back=7)
                df = get_closed_15m_df(raw_df)
                if df.empty or len(df) < 25:
                    rows.append({"Index": name, "LTP": 0, "RSI(14)": 0, "EMA20": 0, "Signal": "No Data", "Candle": "-", "Volume": 0})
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
                    "Volume": int(last["volume"]),
                })
            res_df = pd.DataFrame(rows)
            st.dataframe(res_df, use_container_width=True, hide_index=True)
            if send_idx_tg and not res_df.empty:
                msg = f"<b>📊 भारत मार्केट 15m Index Update ({now_ist().strftime('%H:%M')})</b>\n"
                for _, r in res_df.iterrows():
                    msg += f"\n• <b>{r['Index']}</b>: {r['LTP']} | {r['Signal']} | RSI: {r['RSI(14)']} | {r['Candle']} | Vol: {r['Volume']:,}"
                send_telegram_message(msg)

# ---------------------------------------------------------------------------
# TAB 2: F&O STOCKS — 15M S/R CANDLESTICK + CHANGE IN OI (NO FILTER SLIDERS)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[1]:
    st.subheader("2️⃣ F&O Stocks — 15m S/R Candlestick + Change in OI")
    st.caption("फक्त 15 मिनिटांच्या पूर्ण क्लोज झालेल्या कॅण्डलवर PDH, PDL, PDC, Day Open, Day High, Day Low या लेव्हलवर बनलेले व्हॅलिड Bullish/Bearish पॅटर्न (फॉल्स सिग्नल वगळून).")

    # ऑटो दर 15 मिनिटांनी अलर्ट चेक
    cur_dt = now_ist()
    slot_key = cur_dt.strftime("%Y-%m-%d_%H_") + str(cur_dt.minute // 15)
    run_manual = st.button("🚀 F&O 15m फास्ट स्कॅन करा")

    if fyers is not None and (run_manual or st.session_state["last_tab2_alert_key"] != slot_key):
        with st.spinner("F&O स्टॉक्स 15m कॅण्डल + Change in OI स्कॅन होत आहे..."):
            df_t2 = run_fast_15m_scan(fyers, fno_list, include_oi=True, max_workers=8)
            st.session_state["tab2_df"] = df_t2
            st.session_state["last_tab2_alert_key"] = slot_key

            if not df_t2.empty:
                for _, r in df_t2.iterrows():
                    a_id = f"FNO_{r['स्टॉक नाव']}_{r['Candle Time']}_{r['Pattern']}"
                    if a_id not in st.session_state["sent_candle_alerts"]:
                        st.session_state["sent_candle_alerts"].add(a_id)
                        msg = (
                            f"<b>🚨 F&O 15m Alert ({r['Candle Time']} IST)</b>\n"
                            f"• <b>स्टॉक:</b> {r['स्टॉक नाव']}\n"
                            f"• <b>Sentiment:</b> {r['Sentiment & %']}\n"
                            f"• <b>Pattern:</b> {r['Pattern']} @ {r['S/R Level']}\n"
                            f"• <b>Close:</b> ₹{r['Close']} | <b>Volume:</b> {r['Volume']:,}\n"
                            f"• <b>Call Writing:</b> {r['Call Writing']:,} | <b>Put Writing:</b> {r['Put Writing']:,}\n"
                            f"• <b>OI फरक:</b> {r['फरक कोणत्या साईडला जास्त']}"
                        )
                        send_telegram_message(msg)
    elif fyers is None:
        st.error("कृपया आधी Fyers Access Token सेट करा.")

    df_show = st.session_state.get("tab2_df", pd.DataFrame())
    if not df_show.empty:
        disp_cols = [
            "Sentiment & %",
            "स्टॉक नाव",
            "Call Writing",
            "Put Writing",
            "फरक कोणत्या साईडला जास्त",
            "Pattern",
            "S/R Level",
            "Close",
            "Volume",
            "Candle Time",
        ]
        st.success(f"✅ {len(df_show)} व्हॅलिड F&O स्टॉक्स सापडले!")
        st.dataframe(df_show[disp_cols], use_container_width=True, hide_index=True)
    else:
        st.info("सध्या 15m S/R वर कोणताही व्हॅलिड क्लोज्ड कॅण्डलस्टिक पॅटर्न सापडला नाही. दर 15 मिनिटांनी ऑटो-अपडेट होईल.")

# ---------------------------------------------------------------------------
# TAB 3: NIFTY 500 — 15M S/R CANDLESTICK (NO FILTER SLIDERS)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("3️⃣ Nifty 500 — 15m S/R Candlestick")
    st.caption("फक्त 15 मिनिटांच्या पूर्ण क्लोज झालेल्या कॅण्डलवर PDH, PDL, PDC, Day Open, Day High, Day Low या लेव्हलवर बनलेले व्हॅलिड Bullish/Bearish पॅटर्न (फॉल्स सिग्नल वगळून).")

    cur_dt = now_ist()
    slot_key = cur_dt.strftime("%Y-%m-%d_%H_") + str(cur_dt.minute // 15)
    run_manual_t3 = st.button("🚀 Nifty 500 15m फास्ट स्कॅन करा")

    if fyers is not None and (run_manual_t3 or st.session_state["last_tab3_alert_key"] != slot_key):
        with st.spinner("Nifty 500 स्टॉक्स 15m कॅण्डल स्कॅन होत आहे..."):
            df_t3 = run_fast_15m_scan(fyers, n500_list, include_oi=False, max_workers=10)
            st.session_state["tab3_df"] = df_t3
            st.session_state["last_tab3_alert_key"] = slot_key

            if not df_t3.empty:
                for _, r in df_t3.head(15).iterrows():
                    a_id = f"N500_{r['स्टॉक नाव']}_{r['Candle Time']}_{r['Pattern']}"
                    if a_id not in st.session_state["sent_candle_alerts"]:
                        st.session_state["sent_candle_alerts"].add(a_id)
                        msg = (
                            f"<b>🚨 Nifty 500 15m Alert ({r['Candle Time']} IST)</b>\n"
                            f"• <b>स्टॉक:</b> {r['स्टॉक नाव']}\n"
                            f"• <b>Sentiment:</b> {r['Sentiment & %']}\n"
                            f"• <b>Pattern:</b> {r['Pattern']} @ {r['S/R Level']}\n"
                            f"• <b>Close:</b> ₹{r['Close']} | <b>Volume:</b> {r['Volume']:,}"
                        )
                        send_telegram_message(msg)
    elif fyers is None:
        st.error("कृपया आधी Fyers Access Token सेट करा.")

    df_show3 = st.session_state.get("tab3_df", pd.DataFrame())
    if not df_show3.empty:
        disp_cols = [
            "Sentiment & %",
            "स्टॉक नाव",
            "Call Writing",
            "Put Writing",
            "फरक कोणत्या साईडला जास्त",
            "Pattern",
            "S/R Level",
            "Close",
            "Volume",
            "Candle Time",
        ]
        st.success(f"✅ {len(df_show3)} व्हॅलिड Nifty 500 स्टॉक्स सापडले!")
        st.dataframe(df_show3[disp_cols], use_container_width=True, hide_index=True)
    else:
        st.info("सध्या 15m S/R वर कोणताही व्हॅलिड क्लोज्ड कॅण्डलस्टिक पॅटर्न सापडला नाही. दर 15 मिनिटांनी ऑटो-अपडेट होईल.")

# ---------------------------------------------------------------------------
# TAB 4: F&O DAILY TIMEFRAME TECHNICAL ANALYSIS (3:15 PM - 3:25 PM)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[3]:
    st.subheader("4️⃣ F&O Daily Technical Analysis (3:15 ते 3:25 PM — Next Day Outlook)")
    st.caption("फक्त F&O स्टॉक्सचे Daily Timeframe वरून तांत्रिक विश्लेषण (3:15 PM ते 3:25 PM दरम्यान ऑटो-स्कॅन आणि Telegram अलर्ट).")

    cur_dt = now_ist()
    in_window = (cur_dt.hour == 15 and 15 <= cur_dt.minute <= 25)
    day_key = cur_dt.strftime("%Y-%m-%d")
    run_manual_t4 = st.button("🚀 F&O Daily (Next-Day) अनालिसिस आता चालवा")

    if fyers is not None and (run_manual_t4 or (in_window and st.session_state["last_tab4_alert_key"] != day_key)):
        with st.spinner("F&O स्टॉक्सचे Daily Timeframe अनालिसिस होत आहे..."):
            df_t4 = run_fast_fno_daily_scan(fyers, fno_list, max_workers=8)
            st.session_state["tab4_df"] = df_t4
            if in_window or run_manual_t4:
                st.session_state["last_tab4_alert_key"] = day_key
            if not df_t4.empty and (in_window or run_manual_t4):
                msg = f"<b>🌆 F&O Daily Technical Outlook ({cur_dt.strftime('%d-%b %H:%M IST')})</b>\n"
                for _, r in df_t4.head(12).iterrows():
                    msg += (
                        f"\n• <b>{r['स्टॉक नाव']}</b> | {r['Sentiment & %']} | "
                        f"Vol: {r['Volume']:,} | {r['दुसऱ्या दिवसाचा अंदाज']}"
                    )
                send_telegram_message(msg)
    elif fyers is None:
        st.error("कृपया आधी Fyers Access Token सेट करा.")

    df_show4 = st.session_state.get("tab4_df", pd.DataFrame())
    if not df_show4.empty:
        disp_cols4 = [
            "Sentiment & %",
            "स्टॉक नाव",
            "Call Writing",
            "Put Writing",
            "फरक कोणत्या साईडला जास्त",
            "Close",
            "Chg %",
            "Volume",
            "RSI (14)",
            "Candle",
            "दुसऱ्या दिवसाचा अंदाज",
        ]
        st.success(f"✅ {len(df_show4)} F&O स्टॉक्सचे Daily विश्लेषण तयार आहे!")
        st.dataframe(df_show4[disp_cols4], use_container_width=True, hide_index=True)
    else:
        st.info("3:15 ते 3:25 PM दरम्यान ऑटो-स्कॅन चालेल किंवा वरच्या बटणावर क्लिक करून आता तपासा.")

# ---------------------------------------------------------------------------
# TAB 5: POST-MARKET NEWS
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[4]:
    st.subheader("5️⃣ Post-Market महत्त्वाच्या बातम्या (Next-Day Stock News)")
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
