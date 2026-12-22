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
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse, parse_qs, quote_plus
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
# 2. OPTIONAL FYERS SDK & AUTO-REFRESH IMPORT
# ---------------------------------------------------------------------------
try:
    from fyers_apiv3 import fyersModel
    FYERS_SDK_AVAILABLE = True
except Exception:
    FYERS_SDK_AVAILABLE = False

try:
    from streamlit_autorefresh import st_autorefresh
    AUTOREFRESH_AVAILABLE = True
except Exception:
    AUTOREFRESH_AVAILABLE = False

# ---------------------------------------------------------------------------
# 3. CONSTANTS, DAILY TOKEN CACHE & DEFAULT SETTINGS
# ---------------------------------------------------------------------------
IST_OFFSET = timedelta(hours=5, minutes=30)
TOKEN_CACHE_FILE = ".fyers_daily_token.json"

def now_ist():
    return datetime.utcnow() + IST_OFFSET

def today_str():
    return now_ist().strftime("%Y-%m-%d")

def save_daily_token(token: str):
    """Saves today's Fyers access token to disk so it persists all day."""
    if not token:
        return
    try:
        payload = {"date": today_str(), "access_token": token.strip()}
        with open(TOKEN_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f)
    except Exception:
        pass

def load_daily_token() -> str:
    """Loads today's Fyers access token if it matches today's IST date."""
    if not os.path.exists(TOKEN_CACHE_FILE):
        return ""
    try:
        with open(TOKEN_CACHE_FILE, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if payload.get("date") == today_str() and payload.get("access_token"):
            return str(payload["access_token"]).strip()
    except Exception:
        pass
    return ""

DEFAULT_CLIENT_ID = st.secrets.get("FYERS_CLIENT_ID", "") if hasattr(st, "secrets") else ""
DEFAULT_SECRET_KEY = st.secrets.get("FYERS_SECRET_KEY", "") if hasattr(st, "secrets") else ""
DEFAULT_REDIRECT_URI = st.secrets.get("FYERS_REDIRECT_URI", "https://trade.fyers.in/api-login/redirect-uri/index.html") if hasattr(st, "secrets") else "https://trade.fyers.in/api-login/redirect-uri/index.html"
DEFAULT_ACCESS_TOKEN = load_daily_token() or (st.secrets.get("FYERS_ACCESS_TOKEN", "") if hasattr(st, "secrets") else "")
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
    "auto_alert_enabled": True,    # Automate अलर्ट चालू (Default ON)
    "sent_alerts_15m": set(),      # Deduplication set: (symbol, candle_ts, pattern)
    "last_scan_slot_t2": "",
    "last_scan_slot_t3": "",
    "last_scan_date_t4": "",
    "t2_results_df": pd.DataFrame(),
    "t3_results_df": pd.DataFrame(),
    "t4_results_df": pd.DataFrame(),
    "t5_news_df": pd.DataFrame(),
    "t2_diag": "",
    "t3_diag": "",
    "t4_diag": "",
}.items():
    if key not in st.session_state:
        st.session_state[key] = val

# Ensure cached daily token is loaded into session state if missing
if not st.session_state.get("fyers_access_token"):
    cached_tok = load_daily_token()
    if cached_tok:
        st.session_state["fyers_access_token"] = cached_tok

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
    n500_set = set(n500)
    fno_set = set(fno) if fno else set(n500[:50])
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

def fetch_fno_option_oi(fyers, sym: str):
    """Fetches Call/Put Change in OI using Fyers Option Chain API."""
    if fyers is None:
        return 0, 0, "N/A"
    f_sym = clean_symbol_to_fyers(sym)
    try:
        data = {"symbol": f_sym, "strikecount": 10}
        resp = fyers.optionchain(data=data)
        if not isinstance(resp, dict) or resp.get("s") != "ok":
            return 0, 0, "N/A"
        oc = resp.get("data", {}).get("optionsChain", [])
        call_oi_chg = 0
        put_oi_chg = 0
        for row in oc:
            opt_type = str(row.get("option_type", "")).upper()
            oi_chg = float(row.get("oich", 0) or 0)
            if opt_type == "CE":
                call_oi_chg += oi_chg
            elif opt_type == "PE":
                put_oi_chg += oi_chg
        if put_oi_chg > call_oi_chg:
            side = f"Put Writing जास्त (+{int(put_oi_chg - call_oi_chg):,})"
        elif call_oi_chg > put_oi_chg:
            side = f"Call Writing जास्त (+{int(call_oi_chg - put_oi_chg):,})"
        else:
            side = "समान (Neutral)"
        return int(call_oi_chg), int(put_oi_chg), side
    except Exception:
        return 0, 0, "N/A"

def get_last_closed_candle_df(df: pd.DataFrame, tf_minutes: int = 15) -> pd.DataFrame:
    """Wait until candle is closed: drops the currently forming candle if still open."""
    if df.empty or len(df) < 3:
        return df
    now_t = now_ist()
    last_dt = df.iloc[-1]["dt"]
    if (now_t - last_dt).total_seconds() < tf_minutes * 60:
        return df.iloc[:-1].copy().reset_index(drop=True)
    return df

# ---------------------------------------------------------------------------
# 9. TECHNICAL INDICATORS, S/R LEVELS, PATTERNS (RELAXED CONDITIONS)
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

def detect_candlestick_pattern(df: pd.DataFrame):
    """Relaxed candlestick detection so live & daily scans catch more valid setups."""
    if len(df) < 3:
        return "None", "None"
    c = df.iloc[-1]
    p = df.iloc[-2]
    body = abs(c["close"] - c["open"])
    rng = max(c["high"] - c["low"], 1e-6)
    lower_wick = min(c["open"], c["close"]) - c["low"]
    upper_wick = c["high"] - max(c["open"], c["close"])

    # Strong Bullish
    if c["close"] > c["open"] and p["close"] < p["open"] and c["close"] >= p["open"] and c["open"] <= p["close"]:
        return "Bullish", "Bullish Engulfing"
    if lower_wick >= 1.5 * max(body, 0.0015 * c["close"]) and upper_wick <= 0.45 * rng and c["close"] >= c["open"]:
        return "Bullish", "Bullish Hammer"
    if c["close"] > c["open"] and (body / rng) >= 0.55:
        return "Bullish", "Strong Green Candle"

    # Strong Bearish
    if c["close"] < c["open"] and p["close"] > p["open"] and c["close"] <= p["open"] and c["open"] >= p["close"]:
        return "Bearish", "Bearish Engulfing"
    if upper_wick >= 1.5 * max(body, 0.0015 * c["close"]) and lower_wick <= 0.45 * rng and c["close"] <= c["open"]:
        return "Bearish", "Shooting Star"
    if c["close"] < c["open"] and (body / rng) >= 0.55:
        return "Bearish", "Strong Red Candle"

    # Relaxed momentum fallback
    if c["close"] > c["open"] and c["close"] > p["high"]:
        return "Bullish", "Higher Close Breakout"
    if c["close"] < c["open"] and c["close"] < p["low"]:
        return "Bearish", "Lower Close Breakdown"
    if c["close"] > c["open"]:
        return "Bullish", "Bullish Candle"
    if c["close"] < c["open"]:
        return "Bearish", "Bearish Candle"

    return "None", "None"

def check_sr_and_false_breakout(df_15m: pd.DataFrame):
    """Relaxed S/R check (1.0% tolerance) around PDH/PDL/PDC/Day Open."""
    if df_15m.empty or len(df_15m) < 5:
        return False, "No S/R", "Neutral", False

    last = df_15m.iloc[-1]
    last_day = last["dt"].date()
    today_df = df_15m[df_15m["dt"].dt.date == last_day]
    prev_df = df_15m[df_15m["dt"].dt.date < last_day]
    if today_df.empty or prev_df.empty:
        return False, "Today Range", "Neutral", False

    prev_day = prev_df.iloc[-1]["dt"].date()
    pday_df = prev_df[prev_df["dt"].dt.date == prev_day]

    pdh = float(pday_df["high"].max())
    pdl = float(pday_df["low"].min())
    pdc = float(pday_df.iloc[-1]["close"])
    day_open = float(today_df.iloc[0]["open"])

    levels = {"PDH": pdh, "PDL": pdl, "PDC": pdc, "Day Open": day_open}
    tol = 0.01  # Relaxed from 0.0035 to 0.01 (1.0%)

    best_lbl = "Near Range"
    best_type = "Support" if last["close"] >= pdc else "Resistance"
    best_dist = 999.0

    for lvl_name, lvl_val in levels.items():
        if lvl_val <= 0:
            continue
        dist = abs(last["close"] - lvl_val) / lvl_val
        if dist < best_dist:
            best_dist = dist
            best_lbl = f"{lvl_name} ({round(lvl_val, 2)})"
            best_type = "Support" if last["close"] >= lvl_val else "Resistance"

        near_level = (dist <= tol) or (last["low"] <= lvl_val <= last["high"])
        if near_level:
            is_false_up = (last["high"] > lvl_val) and (last["close"] < lvl_val) and (last["close"] > last["open"])
            is_false_dn = (last["low"] < lvl_val) and (last["close"] > lvl_val) and (last["close"] < last["open"])
            if is_false_up or is_false_dn:
                return False, f"{lvl_name} (False)", "False", True
            return True, f"{lvl_name} ({round(lvl_val, 2)})", best_type, False

    return False, best_lbl, best_type, False

def check_5m_pullback_breakout(fyers, sym: str) -> bool:
    df_5m = fetch_fyers_history_df(fyers, sym, resolution="5", days_back=2)
    df_5m = get_last_closed_candle_df(df_5m, tf_minutes=5)
    if df_5m.empty or len(df_5m) < 4:
        return False
    prev = df_5m.iloc[-2]
    curr = df_5m.iloc[-1]
    is_pullback = prev["close"] <= prev["open"] or prev["low"] <= df_5m.iloc[-3]["low"]
    is_high_break = curr["close"] > prev["high"] and curr["close"] > curr["open"]
    return bool(is_pullback and is_high_break)

def compute_sentiment_score(direction: str, vol_ratio: float, rsi: float, sr_type: str, has_5m: bool, call_oi: int, put_oi: int, on_sr: bool = False):
    score = 45.0
    if on_sr:
        score += 10.0
    if vol_ratio >= 1.5:
        score += 15.0
    elif vol_ratio >= 1.0:
        score += 8.0
    elif vol_ratio >= 0.7:
        score += 4.0

    if direction == "Bullish":
        if rsi >= 50: score += 10.0
        if sr_type == "Support": score += 8.0
        if put_oi > call_oi: score += 8.0
    elif direction == "Bearish":
        if rsi <= 50: score += 10.0
        if sr_type == "Resistance": score += 8.0
        if call_oi > put_oi: score += 8.0
    if has_5m:
        score += 5.0
    return min(round(score, 1), 99.0)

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
# 11. TAB 2: FAST PARALLEL 15M LIVE SCANNER (F&O STOCKS — RELAXED)
# ---------------------------------------------------------------------------
def scan_single_stock_15m(fyers, sym: str, is_fno: bool):
    df = fetch_fyers_history_df(fyers, sym, resolution="15", days_back=7)
    # Use last closed candle if available; fallback to latest live candle if early
    df_c = get_last_closed_candle_df(df, tf_minutes=15)
    if df_c.empty or len(df_c) < 15:
        df_c = df
    if df_c.empty or len(df_c) < 15:
        return None

    last = df_c.iloc[-1]
    prev = df_c.iloc[-2]
    avg_vol = df_c["volume"].iloc[-21:-1].mean() if len(df_c) >= 22 else df_c["volume"].mean()
    vol_ratio = (last["volume"] / avg_vol) if avg_vol and avg_vol > 0 else 1.0

    # Relaxed volume condition: accept vol_ratio >= 0.75 (or rising volume)
    if vol_ratio < 0.75 and last["volume"] < prev["volume"]:
        return None

    direction, pattern = detect_candlestick_pattern(df_c)
    if direction == "None":
        return None

    on_sr, lvl_str, sr_type, is_false = check_sr_and_false_breakout(df_c)
    # Relaxed: skip ONLY clear false breakout, otherwise keep with S/R info
    if is_false:
        return None

    df_c["rsi"] = compute_rsi(df_c["close"], 14)
    rsi_val = float(df_c.iloc[-1]["rsi"]) if pd.notna(df_c.iloc[-1]["rsi"]) else 50.0

    call_oi, put_oi, oi_diff_side = (0, 0, "N/A")
    if is_fno:
        call_oi, put_oi, oi_diff_side = fetch_fno_option_oi(fyers, sym)

    has_5m = False
    if on_sr or vol_ratio >= 1.2:
        has_5m = check_5m_pullback_breakout(fyers, sym)

    score = compute_sentiment_score(direction, vol_ratio, rsi_val, sr_type, has_5m, call_oi, put_oi, on_sr=on_sr)
    candle_ts = str(last["dt"].strftime("%Y-%m-%d %H:%M"))

    return {
        "Sentiment": f"{'🟢 Bullish' if direction == 'Bullish' else '🔴 Bearish'} ({score}%)",
        "Score": score,
        "Direction": direction,
        "Stock": sym,
        "Call Writing (OI Chg)": call_oi,
        "Put Writing (OI Chg)": put_oi,
        "फरक (कोणत्या साईडला जास्त)": oi_diff_side,
        "Pattern": pattern,
        "S/R Level": f"{sr_type} @ {lvl_str}",
        "Volume": int(last["volume"]),
        "Vol Ratio": f"{vol_ratio:.2f}x",
        "Special 5m Setup": "⭐ BEST SETUP (5m Pullback Break)" if has_5m else "-",
        "Candle Time": candle_ts,
        "LTP": round(float(last["close"]), 2),
    }

def run_fast_15m_scan(fyers, symbol_list, is_fno: bool, send_tg: bool = True, tab_label: str = ""):
    results = []
    fetched_ok = 0
    with ThreadPoolExecutor(max_workers=5) as ex:
        futures = {ex.submit(scan_single_stock_15m, fyers, s, is_fno): s for s in symbol_list}
        for fut in as_completed(futures):
            try:
                res = fut.result()
                if res is not None:
                    results.append(res)
                    fetched_ok += 1
            except Exception:
                continue

    diag = f"स्कॅन केलेले स्टॉक्स: {len(symbol_list)} | अटी पूर्ण: {len(results)}"
    if not results:
        return pd.DataFrame(), diag

    df_out = pd.DataFrame(results).sort_values(by="Score", ascending=False).reset_index(drop=True)

    # Send Telegram alerts ONLY when send_tg=True AND auto_alert_enabled=True
    if send_tg and st.session_state.get("auto_alert_enabled", True):
        for _, r in df_out.head(10).iterrows():
            alert_key = (r["Stock"], r["Candle Time"], r["Pattern"])
            if alert_key not in st.session_state["sent_alerts_15m"]:
                st.session_state["sent_alerts_15m"].add(alert_key)
                special_txt = f"\n⭐ <b>SPECIAL: {r['Special 5m Setup']}</b>" if "BEST SETUP" in r["Special 5m Setup"] else ""
                oi_txt = f"\n📊 Call OI Chg: {r['Call Writing (OI Chg)']:,} | Put OI Chg: {r['Put Writing (OI Chg)']:,}\n⚖️ {r['फरक (कोणत्या साईडला जास्त)']}" if is_fno else ""
                msg = (
                    f"<b>🚨 भारत मार्केट 15m ऑटो अलर्ट ({tab_label})</b>\n"
                    f"• <b>{r['Stock']}</b> | {r['Sentiment']}\n"
                    f"• पॅटर्न: <b>{r['Pattern']}</b> @ {r['S/R Level']}\n"
                    f"• LTP: ₹{r['LTP']} | Time: {r['Candle Time']}\n"
                    f"• Volume: <b>{r['Volume']:,}</b> ({r['Vol Ratio']})"
                    f"{oi_txt}{special_txt}"
                )
                send_telegram_message(msg)

    cols = [
        "Sentiment",
        "Stock",
        "LTP",
        "Call Writing (OI Chg)",
        "Put Writing (OI Chg)",
        "फरक (कोणत्या साईडला जास्त)",
        "Pattern",
        "S/R Level",
        "Volume",
        "Vol Ratio",
        "Special 5m Setup",
    ]
    return df_out[cols], diag

# ---------------------------------------------------------------------------
# 12. TAB 3: DAILY TIMEFRAME SCANNER (EVERY 15 MIN LIVE — RELAXED CONDITIONS)
# ---------------------------------------------------------------------------
def scan_daily_investment_stocks(fyers, stock_list, fno_set):
    """Scans F&O + Nifty 500 stocks on DAILY timeframe with relaxed conditions."""
    results = []
    data_ok = 0
    with ThreadPoolExecutor(max_workers=5) as ex:
        futures = {ex.submit(fetch_fyers_history_df, fyers, s, "D", 220): s for s in stock_list}
        for fut in as_completed(futures):
            sym = futures[fut]
            try:
                df = fut.result()
                if df.empty or len(df) < 30:
                    continue
                data_ok += 1
                df["ema20"] = compute_ema(df["close"], 20)
                df["ema50"] = compute_ema(df["close"], 50)
                df["rsi"] = compute_rsi(df["close"], 14)
                last = df.iloc[-1]
                prev = df.iloc[-2]
                avg_vol = df["volume"].iloc[-21:-1].mean() if len(df) >= 22 else df["volume"].mean()
                vol_mult = (last["volume"] / avg_vol) if avg_vol and avg_vol > 0 else 1.0
                direction, pattern = detect_candlestick_pattern(df)
                chg_pct = ((last["close"] - prev["close"]) / prev["close"]) * 100.0 if prev["close"] else 0.0
                rsi_val = float(last["rsi"]) if pd.notna(last["rsi"]) else 50.0

                # Relaxed Daily Filters:
                # 1) Price near or above EMA20 (>= 98% of EMA20) OR Bullish candle
                # 2) RSI between 42 and 78
                near_above_ema20 = last["close"] >= last["ema20"] * 0.98
                good_rsi = 42 <= rsi_val <= 78
                if good_rsi and (near_above_ema20 or direction == "Bullish" or chg_pct >= 0.0):
                    tag = "F&O" if sym in fno_set else "Nifty 500"
                    trend_lbl = "🟢 Strong Bullish" if (last["close"] > last["ema20"] and last["ema20"] >= last["ema50"]) else "🟡 Moderate Bullish / Watch"
                    score = round(min(99.0, 50.0 + max(0, (rsi_val - 42.0)) * 0.8 + min(vol_mult * 8.0, 20.0) + (8.0 if last["close"] > last["ema20"] else 0.0)), 1)
                    results.append({
                        "Stock": sym,
                        "Category": tag,
                        "Outlook (गुंतवणूक अंदाज)": trend_lbl,
                        "Score %": score,
                        "Close": round(float(last["close"]), 2),
                        "Chg %": round(chg_pct, 2),
                        "RSI (14)": round(rsi_val, 2),
                        "EMA20": round(float(last["ema20"]), 2),
                        "EMA50": round(float(last["ema50"]), 2),
                        "Vol Mult": f"{vol_mult:.2f}x",
                        "Pattern": pattern if pattern != "None" else "-",
                    })
            except Exception:
                continue

    diag = f"एकूण तपासलेले: {len(stock_list)} | Fyers डेटा मिळाला: {data_ok} | अटी पूर्ण: {len(results)}"
    if not results:
        return pd.DataFrame(), diag
    return pd.DataFrame(results).sort_values(by="Score %", ascending=False).reset_index(drop=True), diag

# ---------------------------------------------------------------------------
# 13. TAB 4: STOCK-WISE NEWS TABLE FETCHER
# ---------------------------------------------------------------------------
@st.cache_data(ttl=600)
def fetch_stock_news_list(symbols_list):
    """Fetches latest news for each stock and returns a clean tabular list."""
    rows = []
    targets = list(symbols_list)[:15]
    if not targets:
        url = "https://news.google.com/rss/search?q=NSE+BSE+Indian+stock+market+news&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            r = requests.get(url, timeout=10)
            if r.status_code == 200:
                root = ET.fromstring(r.content)
                for it in root.findall(".//item")[:15]:
                    rows.append({
                        "Stock": "MARKET",
                        "News Title": it.findtext("title", ""),
                        "Published": it.findtext("pubDate", ""),
                        "Link": it.findtext("link", ""),
                    })
        except Exception:
            pass
        return pd.DataFrame(rows)

    for sym in targets:
        q = quote_plus(f"{sym} NSE stock share news")
        url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            r = requests.get(url, timeout=8)
            if r.status_code == 200:
                root = ET.fromstring(r.content)
                items = root.findall(".//item")[:2]
                for it in items:
                    rows.append({
                        "Stock": sym,
                        "News Title": it.findtext("title", ""),
                        "Published": it.findtext("pubDate", ""),
                        "Link": it.findtext("link", ""),
                    })
        except Exception:
            continue
    return pd.DataFrame(rows)

# ---------------------------------------------------------------------------
# 14. HEADER & SETTINGS (WITH DAILY CACHED FYERS LOGIN)
# ---------------------------------------------------------------------------
st.title("📊 भारत मार्केट — SMF + MTF Order Block Screener")

# Auto-refresh every 15 minutes when auto alerts are ON
if st.session_state.get("auto_alert_enabled", True) and AUTOREFRESH_AVAILABLE:
    st_autorefresh(interval=15 * 60 * 1000, key="auto_scan_15m_refresh")

fyers = get_fyers_client()
if fyers is not None:
    st.success(f"✅ आजचा ({today_str()}) Fyers Access Token सक्रिय आहे! (आज दिवसभर पुन्हा लॉगिन करण्याची गरज नाही)")
else:
    st.warning("⚠️ Fyers Access Token सेट नाही. खालील Settings मध्ये जाऊन दिवसातून एकदाच लॉगिन करा.")

with st.expander("🔑 Fyers Daily Auto-Login & API Settings"):
    c1, c2 = st.columns(2)
    with c1:
        st.session_state["fyers_client_id"] = st.text_input("Fyers Client ID", value=st.session_state["fyers_client_id"])
        st.session_state["fyers_secret_key"] = st.text_input("Fyers Secret Key", value=st.session_state["fyers_secret_key"], type="password")
    with c2:
        st.session_state["fyers_redirect_uri"] = st.text_input("Redirect URI", value=st.session_state["fyers_redirect_uri"])
        manual_tok = st.text_input("Access Token (Auto किंवा Manual)", value=st.session_state["fyers_access_token"], type="password")
        if manual_tok and manual_tok != st.session_state["fyers_access_token"]:
            st.session_state["fyers_access_token"] = manual_tok
            save_daily_token(manual_tok)

    st.markdown("---")
    st.caption("🔐 **Fyers Daily Login (एकदाच लॉगिन करून आज दिवसभरासाठी Token सेव्ह करा):**")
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
                save_daily_token(tok)
                st.success("✅ Access Token आज दिवसभरासाठी यशस्वीरित्या सेव्ह झाला!")
                st.rerun()
            else:
                st.error(f"Token जनरेट करताना एरर: {msg}")

with st.expander("📲 Telegram & Mobile Notification Settings"):
    t1, t2 = st.columns(2)
    with t1:
        st.session_state["tg_bot_token"] = st.text_input("Telegram Bot Token", value=st.session_state["tg_bot_token"], type="password")
    with t2:
        st.session_state["tg_chat_id"] = st.text_input("Telegram Chat ID", value=st.session_state["tg_chat_id"])
    st.session_state["auto_alert_enabled"] = st.toggle(
        "🔔 Automate Telegram अलर्ट चालू ठेवा (दर 15 मिनिटांनी ऑटो स्कॅनवेळी)",
        value=st.session_state["auto_alert_enabled"],
    )
    if st.button("🔔 टेस्ट अलर्ट पाठवा"):
        ok = send_telegram_message(f"✅ <b>भारत मार्केट</b> Telegram कनेक्शन यशस्वी! ({now_ist().strftime('%d-%b %H:%M IST')})")
        st.success("Telegram अलर्ट पाठवला!" if ok else "Telegram सेटिंग्स तपासा.")

st.subheader("🌐 Global Markets Performance (यादी)")
gm_df = fetch_global_markets()
st.dataframe(gm_df, use_container_width=True, hide_index=True)

n500_list, fno_list, n500_non_fno = get_universes()
combined_fno_n500 = sorted(list(set(fno_list) | set(n500_list)))
st.caption(f"Nifty 500: {len(n500_list)} | F&O: {len(fno_list)} | Nifty 500 (F&O वगळून): {len(n500_non_fno)} | एकूण (F&O + Nifty 500): {len(combined_fno_n500)}")

# ---------------------------------------------------------------------------
# 15. VERTICALLY STACKED TABS
# ---------------------------------------------------------------------------
TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (15m Live + Candlestick + Relaxed)",
    "2️⃣ FnO Stocks (दर 15 मिनिटांनी Live Auto Scan + S/R + OI Chg)",
    "3️⃣ Daily Timeframe Scan (F&O + Nifty 500 — दर 15 मिनिटांनी Live Auto Scan)",
    "4️⃣ स्टॉक व त्यासंबंधी बातम्या (Stock News List)",
]
selected_tab = st.radio("विभाग निवडा:", TAB_OPTIONS, index=1, label_visibility="collapsed")
st.divider()

current_time_ist = now_ist()
current_slot_15m = f"{current_time_ist.strftime('%Y-%m-%d %H:')}{(current_time_ist.minute // 15) * 15:02d}"

# ---------------------------------------------------------------------------
# TAB 1: NIFTY & BANKNIFTY 15M LIVE (RELAXED)
# ---------------------------------------------------------------------------
if selected_tab == TAB_OPTIONS[0]:
    st.subheader("1️⃣ Nifty & BankNifty (15m Live + Candlestick)")
    if st.button("🔍 Nifty & BankNifty तपासा"):
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            rows = []
            for name, sym in [("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]:
                df = fetch_fyers_history_df(fyers, sym, resolution="15", days_back=7)
                df_c = get_last_closed_candle_df(df, 15)
                if df_c.empty or len(df_c) < 15:
                    df_c = df
                if df_c.empty or len(df_c) < 15:
                    rows.append({"Index": name, "LTP": 0, "RSI(14)": 0, "EMA20": 0, "Signal": "No Data", "Candle": "-"})
                    continue
                df_c["rsi"] = compute_rsi(df_c["close"], 14)
                df_c["ema20"] = compute_ema(df_c["close"], 20)
                last = df_c.iloc[-1]
                direction, pat = detect_candlestick_pattern(df_c)
                signal = direction if direction != "None" else ("Bullish" if last["close"] >= last["ema20"] else "Bearish")
                rows.append({
                    "Index": name,
                    "LTP": round(last["close"], 2),
                    "RSI(14)": round(float(last["rsi"]) if pd.notna(last["rsi"]) else 50.0, 2),
                    "EMA20": round(float(last["ema20"]), 2),
                    "Signal": signal,
                    "Candle": pat if pat != "None" else "-",
                })
            res_df = pd.DataFrame(rows)
            st.dataframe(res_df, use_container_width=True, hide_index=True)

# ---------------------------------------------------------------------------
# TAB 2: F&O STOCKS (15m LIVE AUTO SCAN EVERY 15 MIN — RELAXED)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[1]:
    st.subheader("2️⃣ FnO Stocks — दर 15 मिनिटांनी लाइव्ह ऑटो स्कॅनर (शिथिल अटी)")
    st.caption(f"लाइव्ह मार्केट डेटा दर 15 मिनिटांनी स्कॅन होतो ({current_slot_15m} IST) | ऑटो अलर्ट: {'🟢 चालू' if st.session_state['auto_alert_enabled'] else '🔴 बंद'}")

    auto_run_t2 = fyers is not None and st.session_state["last_scan_slot_t2"] != current_slot_15m
    manual_t2 = st.button("🚀 आता पुन्हा FnO 15m स्कॅन करा (नो नोटिफिकेशन)")

    if auto_run_t2 or manual_t2:
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            is_auto = bool(auto_run_t2 and not manual_t2)
            with st.spinner("FnO स्टॉक्सचे 15m वेगवान लाइव्ह स्कॅनिंग सुरू आहे..."):
                df_res, diag = run_fast_15m_scan(
                    fyers, fno_list, is_fno=True, send_tg=is_auto, tab_label="FnO 15m"
                )
                st.session_state["t2_results_df"] = df_res
                st.session_state["t2_diag"] = diag
                if is_auto:
                    st.session_state["last_scan_slot_t2"] = current_slot_15m

    if st.session_state.get("t2_diag"):
        st.caption(st.session_state["t2_diag"])

    df_t2 = st.session_state["t2_results_df"]
    if not df_t2.empty:
        st.success(f"✅ {len(df_t2)} FnO स्टॉक्स सापडले (उतरत्या क्रमाने).")
        st.dataframe(df_t2, use_container_width=True, hide_index=True)
    else:
        st.info("सध्या या 15m स्लॉटमध्ये कोणताही FnO स्टॉक आढळला नाही.")

# ---------------------------------------------------------------------------
# TAB 3: DAILY TIMEFRAME SCAN (F&O + NIFTY 500 — EVERY 15 MIN LIVE AUTO SCAN)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("3️⃣ Daily Timeframe Scan (F&O + Nifty 500) — दर 15 मिनिटांनी लाइव्ह ऑटो स्कॅन")
    st.caption(f"फक्त या टॅबमध्ये Daily Timeframe वर दर 15 मिनिटांनी लाइव्ह मार्केट डेटा स्कॅन होतो ({current_slot_15m} IST) | शिथिल अटी: RSI 42-78, EMA20 जवळ/वर किंवा Bullish कॅण्डल.")

    auto_run_t3 = fyers is not None and st.session_state["last_scan_slot_t3"] != current_slot_15m
    manual_t3 = st.button("🔍 आता पुन्हा Daily Timeframe स्कॅन चालवा")

    if auto_run_t3 or manual_t3:
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            is_auto = bool(auto_run_t3 and not manual_t3)
            with st.spinner("F&O + Nifty 500 चे Daily Timeframe लाइव्ह स्कॅनिंग सुरू आहे..."):
                df_res, diag = scan_daily_investment_stocks(
                    fyers, combined_fno_n500[:150], set(fno_list)
                )
                st.session_state["t3_results_df"] = df_res
                st.session_state["t3_diag"] = diag
                if is_auto:
                    st.session_state["last_scan_slot_t3"] = current_slot_15m

    if st.session_state.get("t3_diag"):
        st.caption(st.session_state["t3_diag"])

    df_t3 = st.session_state["t3_results_df"]
    if not df_t3.empty:
        st.success(f"✅ {len(df_t3)} स्टॉक्स (F&O + Nifty 500) Daily Timeframe वर आढळले!")
        st.dataframe(df_t3, use_container_width=True, hide_index=True)
    else:
        st.info("सध्या Daily Timeframe वर अटी पूर्ण करणारे स्टॉक्स आढळले नाहीत किंवा वरचे बटण दाबून पुन्हा तपासा.")

# ---------------------------------------------------------------------------
# TAB 4: STOCK-WISE NEWS LIST (TABULAR VIEW)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[3]:
    st.subheader("4️⃣ स्टॉक व त्यासंबंधी बातम्या (यादी स्वरूपात)")
    st.caption("वरील स्कॅनमध्ये आढळलेले स्टॉक्स आणि त्यांच्या ताज्या बातम्या येथे यादी स्वरूपात दिसतील.")

    detected_stocks = []
    for k in ["t2_results_df", "t3_results_df"]:
        tmp_df = st.session_state.get(k, pd.DataFrame())
        if isinstance(tmp_df, pd.DataFrame) and not tmp_df.empty and "Stock" in tmp_df.columns:
            detected_stocks.extend(tmp_df["Stock"].dropna().astype(str).tolist())
    detected_stocks = list(dict.fromkeys(detected_stocks))

    if st.button("📰 स्टॉक व त्यांच्या ताज्या बातम्या आणा"):
        with st.spinner("स्टॉकनुसार ताज्या बातम्या शोधत आहे..."):
            st.session_state["t5_news_df"] = fetch_stock_news_list(detected_stocks)

    df_t5 = st.session_state.get("t5_news_df", pd.DataFrame())
    if not df_t5.empty:
        st.dataframe(
            df_t5,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Link": st.column_config.LinkColumn("बातमी लिंक", display_text="वाचा 🔗")
            },
        )
    else:
        st.info("बातम्या पाहण्यासाठी वरील 'स्टॉक व त्यांच्या ताज्या बातम्या आणा' बटण दाबा.")
