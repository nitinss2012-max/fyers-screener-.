# -*- coding: utf-8 -*-
import os
import json
import time
import re
import requests
import pandas as pd
import numpy as np
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse, parse_qs, quote_plus
from datetime import datetime, timedelta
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

NEW_FNO_DEC_2026 = [
    ("CUPID", "Healthcare"),
    ("GROWW", "Financial Services"),
    ("HBLENGINE", "Capital Goods"),
    ("LENSKART", "Consumer Services"),
    ("LLOYDSME", "Metals & Mining"),
    ("TDPOWERSYS", "Capital Goods"),
    ("WOCKPHARMA", "Healthcare"),
]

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
    "auto_alert_enabled": True,
    "sent_alerts_15m": set(),      # Deduplication set: (symbol, candle_ts, pattern)
    "last_scan_slot_t2": "",
    "last_scan_slot_t3": "",
    "last_scan_date_t4": "",
    "last_fyers_error": "",        # Stores exact Fyers API error for diagnostics
    "t2_results_df": pd.DataFrame(),
    "t3_results_df": pd.DataFrame(),
    "t4_results_df": pd.DataFrame(),
    "t5_news_df": pd.DataFrame(),
    "t6_pullback_df": pd.DataFrame(),
    "t2_diag": "",
    "t3_diag": "",
    "t4_diag": "",
    "t6_diag": "",
}.items():
    if key not in st.session_state:
        st.session_state[key] = val

if not st.session_state.get("fyers_access_token"):
    cached_tok = load_daily_token()
    if cached_tok:
        st.session_state["fyers_access_token"] = cached_tok

# ---------------------------------------------------------------------------
# 5. FYERS OAUTH LOGIN HELPERS (AUTO-GENERATED LINK)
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
    if not FYERS_SDK_AVAILABLE or not client_id.strip() or not secret_key.strip() or not redirect_uri.strip():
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
# 7. LOAD UNIVERSE (NIFTY 500 & F&O) — AUTO-HANDLES COMMA, TAB & SPACE CSV
# ---------------------------------------------------------------------------
def read_stock_csv_standardized(filepath: str) -> pd.DataFrame:
    """
    Reads either comma-separated (symbol,sector) OR tab/space-separated (Symbol Sector)
    stock list files and returns a clean DataFrame with exact columns: ['symbol', 'sector'].
    """
    if not os.path.exists(filepath):
        return pd.DataFrame(columns=["symbol", "sector"])

    rows = []
    try:
        with open(filepath, "r", encoding="utf-8-sig", errors="ignore") as f:
            lines = [ln.strip() for ln in f.readlines() if ln.strip()]
    except Exception:
        return pd.DataFrame(columns=["symbol", "sector"])

    if not lines:
        return pd.DataFrame(columns=["symbol", "sector"])

    first_line = lines[0]
    is_comma_csv = "," in first_line

    if is_comma_csv:
        try:
            df = pd.read_csv(filepath, encoding="utf-8-sig")
            df.columns = [str(c).strip().lower() for c in df.columns]
            sym_col = next(
                (c for c in ["symbol", "ticker", "stock", "nse_symbol", "tradingsymbol"] if c in df.columns),
                df.columns[0],
            )
            sec_col = next(
                (c for c in ["sector", "industry", "group"] if c in df.columns),
                None,
            )
            for _, r in df.iterrows():
                s = str(r.get(sym_col, "")).strip().upper().replace("NSE:", "").replace("-EQ", "")
                sec = str(r.get(sec_col, "")).strip() if sec_col else ""
                if s and s not in ("NAN", "SYMBOL", "TICKER"):
                    if sec.upper() == "NAN":
                        sec = ""
                    rows.append({"symbol": s, "sector": sec})
        except Exception:
            pass
    else:
        # Handle tab-separated or multi-space-separated files (like nifty500_stocks.csv)
        for idx, ln in enumerate(lines):
            parts = re.split(r"\t+|\s{2,}|\s+", ln, maxsplit=1)
            s = parts[0].strip().upper().replace("NSE:", "").replace("-EQ", "")
            sec = parts[1].strip() if len(parts) > 1 else ""
            if idx == 0 and s in ("SYMBOL", "TICKER", "STOCK", "NSE_SYMBOL", "TRADINGSYMBOL"):
                continue
            if s:
                rows.append({"symbol": s, "sector": sec})

    if not rows:
        return pd.DataFrame(columns=["symbol", "sector"])

    out_df = pd.DataFrame(rows).drop_duplicates(subset=["symbol"]).sort_values("symbol").reset_index(drop=True)
    return out_df

@st.cache_data(ttl=3600)
def load_local_symbol_df(filenames):
    for fname in filenames:
        if os.path.exists(fname):
            df = read_stock_csv_standardized(fname)
            if not df.empty:
                return df, fname
    return pd.DataFrame(columns=["symbol", "sector"]), None

def clean_symbol_to_fyers(sym: str) -> str:
    s = str(sym).strip().upper().replace("NSE:", "").replace("-EQ", "")
    return f"NSE:{s}-EQ"

def get_universes():
    n500_df, n500_file = load_local_symbol_df(["nifty500_stocks.csv", "nifty500.csv", "ind_nifty500list.csv"])
    fno_df, fno_file = load_local_symbol_df(["fno_stocks.csv", "fno.csv"])

    if n500_df.empty:
        fallback = [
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
        n500_df = pd.DataFrame([{"symbol": s, "sector": ""} for s in fallback])

    # Auto-append the 7 new F&O stocks (effective 30 Dec 2026) if missing
    new_fno_df = pd.DataFrame([{"symbol": s, "sector": sec} for s, sec in NEW_FNO_DEC_2026])
    if fno_df.empty:
        fno_df = new_fno_df.copy()
    else:
        existing_fno = set(fno_df["symbol"].tolist())
        missing_rows = new_fno_df[~new_fno_df["symbol"].isin(existing_fno)]
        if not missing_rows.empty:
            fno_df = pd.concat([fno_df, missing_rows], ignore_index=True)

    fno_df = fno_df.drop_duplicates(subset=["symbol"]).sort_values("symbol").reset_index(drop=True)
    n500_df = n500_df.drop_duplicates(subset=["symbol"]).sort_values("symbol").reset_index(drop=True)

    n500_list = n500_df["symbol"].tolist()
    fno_list = fno_df["symbol"].tolist()
    n500_non_fno = sorted(list(set(n500_list) - set(fno_list)))

    return n500_list, fno_list, n500_non_fno, n500_df, fno_df, n500_file, fno_file

# ---------------------------------------------------------------------------
# 8. FYERS CLIENT, HISTORY & OPTION CHAIN (WITH ERROR DIAGNOSTICS)
# ---------------------------------------------------------------------------
def get_fyers_client():
    cid = st.session_state.get("fyers_client_id", "").strip()
    token = st.session_state.get("fyers_access_token", "").strip()
    if not FYERS_SDK_AVAILABLE or not cid or not token:
        return None
    try:
        return fyersModel.FyersModel(client_id=cid, token=token, is_async=False, log_path="")
    except Exception as e:
        st.session_state["last_fyers_error"] = f"Client Error: {e}"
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
        if not isinstance(resp, dict):
            st.session_state["last_fyers_error"] = f"Unexpected response for {f_sym}: {resp}"
            return pd.DataFrame()
        if resp.get("s") != "ok":
            err_msg = resp.get("message") or resp.get("code") or str(resp)
            st.session_state["last_fyers_error"] = f"{f_sym}: {err_msg}"
            return pd.DataFrame()
        if not resp.get("candles"):
            return pd.DataFrame()
        df = pd.DataFrame(resp["candles"], columns=["ts", "open", "high", "low", "close", "volume"])
        df["dt"] = pd.to_datetime(df["ts"], unit="s") + IST_OFFSET
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna().reset_index(drop=True)
        return df
    except Exception as e:
        st.session_state["last_fyers_error"] = f"{f_sym}: {e}"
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
# 9. TECHNICAL INDICATORS, S/R LEVELS, PATTERNS & FALSE BREAKOUT FILTER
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
    if len(df) < 3:
        return "None", "None"
    c = df.iloc[-1]
    p = df.iloc[-2]
    body = abs(c["close"] - c["open"])
    rng = max(c["high"] - c["low"], 1e-6)
    lower_wick = min(c["open"], c["close"]) - c["low"]
    upper_wick = c["high"] - max(c["open"], c["close"])

    # Bullish
    if c["close"] > c["open"] and p["close"] < p["open"] and c["close"] >= p["open"] and c["open"] <= p["close"]:
        return "Bullish", "Bullish Engulfing"
    if lower_wick >= 1.5 * max(body, 0.0015 * c["close"]) and upper_wick <= 0.45 * rng and c["close"] >= c["open"]:
        return "Bullish", "Bullish Hammer"
    if c["close"] > c["open"] and (body / rng) >= 0.55:
        return "Bullish", "Strong Green Candle"

    # Bearish
    if c["close"] < c["open"] and p["close"] > p["open"] and c["close"] <= p["open"] and c["open"] >= p["close"]:
        return "Bearish", "Bearish Engulfing"
    if upper_wick >= 1.5 * max(body, 0.0015 * c["close"]) and lower_wick <= 0.45 * rng and c["close"] <= c["open"]:
        return "Bearish", "Shooting Star"
    if c["close"] < c["open"] and (body / rng) >= 0.55:
        return "Bearish", "Strong Red Candle"

    return "None", "None"

def check_sr_and_false_breakout(df_15m: pd.DataFrame):
    """Checks S/R around Previous Day High, Low, Close & Day Open. Rejects false breakouts."""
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
    tol = 0.006  # 0.6% zone around S/R

    for lvl_name, lvl_val in levels.items():
        if lvl_val <= 0:
            continue
        dist = abs(last["close"] - lvl_val) / lvl_val
        near_level = (dist <= tol) or (last["low"] <= lvl_val <= last["high"])
        if near_level:
            is_false_up = (last["high"] > lvl_val) and (last["close"] < lvl_val) and (last["close"] > last["open"])
            is_false_dn = (last["low"] < lvl_val) and (last["close"] > lvl_val) and (last["close"] < last["open"])
            if is_false_up or is_false_dn:
                return False, f"{lvl_name} (False)", "False", True
            sr_type = "Support" if last["close"] >= lvl_val else "Resistance"
            return True, f"{lvl_name} ({round(lvl_val, 2)})", sr_type, False

    return False, "No S/R", "Neutral", False

def check_5m_pullback_breakout(fyers, sym: str) -> bool:
    """Checks 5m pullback followed by next candle breaking the pullback candle's High."""
    df_5m = fetch_fyers_history_df(fyers, sym, resolution="5", days_back=2)
    df_5m = get_last_closed_candle_df(df_5m, tf_minutes=5)
    if df_5m.empty or len(df_5m) < 4:
        return False
    prev = df_5m.iloc[-2]
    curr = df_5m.iloc[-1]
    is_pullback = prev["close"] <= prev["open"] or prev["low"] <= df_5m.iloc[-3]["low"]
    is_high_break = curr["close"] > prev["high"] and curr["close"] > curr["open"]
    return bool(is_pullback and is_high_break)

def compute_sentiment_score(direction: str, vol_ratio: float, rsi: float, sr_type: str, has_5m: bool, call_oi: int, put_oi: int):
    score = 50.0
    if vol_ratio >= 1.5:
        score += 15.0
    elif vol_ratio >= 1.1:
        score += 8.0
    if direction == "Bullish":
        if rsi >= 50: score += 10.0
        if sr_type == "Support": score += 10.0
        if put_oi > call_oi: score += 10.0
    elif direction == "Bearish":
        if rsi <= 50: score += 10.0
        if sr_type == "Resistance": score += 10.0
        if call_oi > put_oi: score += 10.0
    if has_5m:
        score += 5.0
    return min(round(score, 1), 99.0)

# ---------------------------------------------------------------------------
# 10. GLOBAL MARKETS PERFORMANCE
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
# 11. TAB 2 & TAB 3: FAST PARALLEL 15M CLOSED-CANDLE SCANNER
# ---------------------------------------------------------------------------
def scan_single_stock_15m(fyers, sym: str, is_fno: bool):
    df = fetch_fyers_history_df(fyers, sym, resolution="15", days_back=7)
    df_c = get_last_closed_candle_df(df, tf_minutes=15)
    if df_c.empty or len(df_c) < 15:
        return None, False

    last = df_c.iloc[-1]
    prev = df_c.iloc[-2]
    avg_vol = df_c["volume"].iloc[-21:-1].mean() if len(df_c) >= 22 else df_c["volume"].mean()
    vol_ratio = (last["volume"] / avg_vol) if avg_vol and avg_vol > 0 else 1.0

    # Strict: rising volume required
    if last["volume"] <= prev["volume"] and vol_ratio < 1.1:
        return None, True

    direction, pattern = detect_candlestick_pattern(df_c)
    if direction == "None":
        return None, True

    # Strict: only S/R patterns & no false breakouts
    on_sr, lvl_str, sr_type, is_false = check_sr_and_false_breakout(df_c)
    if not on_sr or is_false:
        return None, True

    df_c["rsi"] = compute_rsi(df_c["close"], 14)
    rsi_val = float(df_c.iloc[-1]["rsi"]) if pd.notna(df_c.iloc[-1]["rsi"]) else 50.0

    call_oi, put_oi, oi_diff_side = (0, 0, "N/A")
    if is_fno:
        call_oi, put_oi, oi_diff_side = fetch_fno_option_oi(fyers, sym)

    has_5m = check_5m_pullback_breakout(fyers, sym)
    score = compute_sentiment_score(direction, vol_ratio, rsi_val, sr_type, has_5m, call_oi, put_oi)
    candle_ts = str(last["dt"].strftime("%Y-%m-%d %H:%M"))

    return {
        "Sentiment & %": f"{'🟢 Bullish' if direction == 'Bullish' else '🔴 Bearish'} ({score}%)",
        "Score": score,
        "Stock": sym,
        "Call Writing": call_oi,
        "Put Writing": put_oi,
        "फरक (कोणत्या साईडला जास्त)": oi_diff_side,
        "Pattern": pattern,
        "S/R Level": f"{sr_type} @ {lvl_str}",
        "Volume": int(last["volume"]),
        "Vol Ratio": f"{vol_ratio:.2f}x",
        "Special 5m Setup": "⭐ BEST SETUP (5m Pullback High Break)" if has_5m else "-",
        "Candle Time": candle_ts,
        "LTP": round(float(last["close"]), 2),
    }, True

def run_fast_15m_scan(fyers, symbol_list, is_fno: bool, send_tg: bool = True, tab_label: str = ""):
    st.session_state["last_fyers_error"] = ""
    results = []
    data_ok = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futures = {ex.submit(scan_single_stock_15m, fyers, s, is_fno): s for s in symbol_list}
        for fut in as_completed(futures):
            try:
                res, ok = fut.result()
                if ok:
                    data_ok += 1
                if res is not None:
                    results.append(res)
            except Exception:
                continue

    diag = (
        f"स्कॅन केलेले स्टॉक्स: {len(symbol_list)} | "
        f"Fyers डेटा मिळाले: {data_ok} | "
        f"अटी पूर्ण (S/R + Rising Vol + Closed Candle): {len(results)}"
    )
    if not results:
        return pd.DataFrame(), diag

    df_out = pd.DataFrame(results).sort_values(by="Score", ascending=False).reset_index(drop=True)

    if send_tg and st.session_state.get("auto_alert_enabled", True):
        for _, r in df_out.head(10).iterrows():
            alert_key = (r["Stock"], r["Candle Time"], r["Pattern"])
            if alert_key not in st.session_state["sent_alerts_15m"]:
                st.session_state["sent_alerts_15m"].add(alert_key)
                special_txt = f"\n⭐ <b>SPECIAL MENTION: {r['Special 5m Setup']}</b>" if "BEST SETUP" in r["Special 5m Setup"] else ""
                oi_txt = (
                    f"\n📊 Call Writing (OI Chg): {r['Call Writing']:,} | Put Writing (OI Chg): {r['Put Writing']:,}"
                    f"\n⚖️ {r['फरक (कोणत्या साईडला जास्त)']}"
                    if is_fno else ""
                )
                msg = (
                    f"<b>🚨 भारत मार्केट 15m क्लोज्ड-कॅन्डल अलर्ट ({tab_label})</b>\n"
                    f"• मागील 15 मिनिटांचे विश्लेषण ({r['Candle Time']} IST)\n"
                    f"• <b>{r['Stock']}</b> | {r['Sentiment & %']}\n"
                    f"• पॅटर्न: <b>{r['Pattern']}</b> @ {r['S/R Level']}\n"
                    f"• LTP: ₹{r['LTP']}\n"
                    f"• Volume: <b>{r['Volume']:,}</b> ({r['Vol Ratio']})"
                    f"{oi_txt}{special_txt}"
                )
                send_telegram_message(msg)

    cols = [
        "Sentiment & %",
        "Stock",
        "Call Writing",
        "Put Writing",
        "फरक (कोणत्या साईडला जास्त)",
        "LTP",
        "Pattern",
        "S/R Level",
        "Volume",
        "Vol Ratio",
        "Special 5m Setup",
        "Candle Time",
    ]
    return df_out[cols], diag

# ---------------------------------------------------------------------------
# 12. TAB 4: DAILY TIMEFRAME SCAN (3:15 PM - 3:25 PM IST)
# ---------------------------------------------------------------------------
def scan_daily_315_325(fyers, stock_list, fno_set):
    st.session_state["last_fyers_error"] = ""
    results = []
    data_ok = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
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

                if last["close"] >= last["ema20"] and 45 <= rsi_val <= 78:
                    outlook = "🟢 उद्या तेजीची शक्यता (Bullish)" if (last["ema20"] >= last["ema50"] and chg_pct >= 0) else "🟡 सकारात्मक / वॉचलिस्ट"
                elif last["close"] < last["ema20"] and rsi_val <= 42:
                    outlook = "🔴 उद्या घसरणीची शक्यता (Bearish)"
                else:
                    continue

                score = round(min(99.0, 50.0 + abs(rsi_val - 50.0) * 0.9 + min(vol_mult * 10.0, 25.0)), 1)
                tag = "F&O" if sym in fno_set else "Nifty 500"
                results.append({
                    "Stock": sym,
                    "Category": tag,
                    "उद्याचा अंदाज (Next Day Outlook)": outlook,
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

    diag = f"एकूण तपासलेले: {len(stock_list)} | Fyers डेटा: {data_ok} | निवडलेले: {len(results)}"
    if not results:
        return pd.DataFrame(), diag
    return pd.DataFrame(results).sort_values(by="Score %", ascending=False).reset_index(drop=True), diag

# ---------------------------------------------------------------------------
# 13. TAB 5: MON-SAT LIVE NEWS & STOCK IMPACT TABLE (ORDERED: STOCK -> IMPACT -> NEWS)
# ---------------------------------------------------------------------------
def analyze_news_impact(title: str) -> str:
    t = (title or "").lower()
    pos_kw = ["profit", "surge", "jump", "win", "order", "record", "up", "growth", "buy", "dividend", "expansion", "approval", "rise", "gain", "rally", "strong"]
    neg_kw = ["loss", "fall", "drop", "slump", "penalty", "fine", "probe", "down", "sell", "crash", "weak", "cut", "decline", "lawsuit", "delay"]
    pos_hits = sum(1 for k in pos_kw if k in t)
    neg_hits = sum(1 for k in neg_kw if k in t)
    if pos_hits > neg_hits:
        return "🟢 सकारात्मक (Bullish Impact)"
    elif neg_hits > pos_hits:
        return "🔴 नकारात्मक (Bearish Impact)"
    return "🟡 तटस्थ / वॉच (Neutral)"

@st.cache_data(ttl=600)
def fetch_mon_sat_news_table(symbols_list):
    rows = []
    targets = list(symbols_list)[:18]
    if not targets:
        url = "https://news.google.com/rss/search?q=NSE+BSE+Indian+stock+market+news&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            r = requests.get(url, timeout=10)
            if r.status_code == 200:
                root = ET.fromstring(r.content)
                for it in root.findall(".//item")[:15]:
                    title = it.findtext("title", "")
                    rows.append({
                        "Stock (स्टॉकचे नाव)": "MARKET",
                        "स्टॉकवर परिणाम (Impact)": analyze_news_impact(title),
                        "काय न्यूज आहे (News)": title,
                        "वेळ (Published)": it.findtext("pubDate", ""),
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
                for it in root.findall(".//item")[:2]:
                    title = it.findtext("title", "")
                    rows.append({
                        "Stock (स्टॉकचे नाव)": sym,
                        "स्टॉकवर परिणाम (Impact)": analyze_news_impact(title),
                        "काय न्यूज आहे (News)": title,
                        "वेळ (Published)": it.findtext("pubDate", ""),
                        "Link": it.findtext("link", ""),
                    })
        except Exception:
            continue
    return pd.DataFrame(rows)

# ---------------------------------------------------------------------------
# 14. TAB 6: YESTERDAY RED + TODAY GREEN PULLBACK SCANNER (1 DAY & 1 MONTH)
# ---------------------------------------------------------------------------
def scan_yesterday_red_today_green_pullback(
    fyers,
    stock_list,
    fno_set,
    timeframe: str = "1 Day",
    apply_ema_filter: bool = True,
    require_reclaim: bool = False,
):
    """Finds stocks where previous candle (1 Day or 1 Month) was RED and current candle is GREEN (pullback)."""
    st.session_state["last_fyers_error"] = ""
    f_symbols = [clean_symbol_to_fyers(s) for s in stock_list]

    # 1. Batch live quotes (50 symbols per call)
    live_map = {}
    for i in range(0, len(f_symbols), 50):
        chunk = f_symbols[i:i + 50]
        try:
            q = fyers.quotes({"symbols": ",".join(chunk)})
            if isinstance(q, dict) and q.get("s") == "ok":
                for item in q.get("d", []):
                    v = item.get("v", {})
                    live_map[item.get("n", "")] = v
            elif isinstance(q, dict):
                st.session_state["last_fyers_error"] = str(q.get("message") or q)
        except Exception as e:
            st.session_state["last_fyers_error"] = f"Quotes Error: {e}"
        time.sleep(0.2)

    # 2. Historical candles + filter
    results = []
    data_ok = 0
    today_date = now_ist().date()
    days_back = 365 if timeframe == "1 Month" else 95

    def _check_one(sym: str):
        f_sym = clean_symbol_to_fyers(sym)
        live = live_map.get(f_sym)
        if not live:
            return None, False

        today_open = live.get("open_price")
        today_ltp = live.get("lp")
        if today_open is None or today_ltp is None:
            return None, False

        df = fetch_fyers_history_df(fyers, f_sym, resolution="D", days_back=days_back)
        if df.empty or len(df) < 55:
            return None, False

        if timeframe == "1 Month":
            df_m = df.copy()
            df_m["ym"] = df_m["dt"].dt.to_period("M")
            monthly = df_m.groupby("ym", sort=True).agg(
                open=("open", "first"),
                high=("high", "max"),
                low=("low", "min"),
                close=("close", "last"),
                volume=("volume", "sum"),
                dt=("dt", "last"),
            ).reset_index()

            if len(monthly) < 2:
                return None, True

            current_ym = pd.Timestamp(today_date).to_period("M")
            if monthly.iloc[-1]["ym"] == current_ym:
                prev_c = monthly.iloc[-2]
                curr_open = float(monthly.iloc[-1]["open"])
                curr_ltp = float(today_ltp)
            else:
                prev_c = monthly.iloc[-1]
                curr_open = float(today_open)
                curr_ltp = float(today_ltp)

            prev_open, prev_close = float(prev_c["open"]), float(prev_c["close"])
            was_red_prev = prev_close < prev_open
            is_green_curr = curr_ltp > curr_open

            if not (was_red_prev and is_green_curr):
                return None, True

            reclaimed_prev_close = curr_ltp > prev_close
            if require_reclaim and not reclaimed_prev_close:
                return None, True

            if df.iloc[-1]["dt"].date() >= today_date and len(df) >= 2:
                hist_daily = df.iloc[:-1]["close"]
            else:
                hist_daily = df["close"]
            closes = pd.concat([hist_daily, pd.Series([curr_ltp])], ignore_index=True)
            ema_20 = float(compute_ema(closes, 20).iloc[-1])
            ema_50 = float(compute_ema(closes, 50).iloc[-1])

            if apply_ema_filter and not (curr_ltp > ema_50 and ema_20 >= ema_50 * 0.99):
                return None, True

            chg_from_prev_close = ((curr_ltp - prev_close) / prev_close * 100.0) if prev_close else 0.0
            curr_green_pct = ((curr_ltp - curr_open) / curr_open * 100.0) if curr_open else 0.0
            tag = "F&O" if sym in fno_set else "Nifty 500"

            return {
                "Stock": sym,
                "Category": tag,
                "Timeframe": "1 Month",
                "Prev Close": round(prev_close, 2),
                "Curr Open": round(curr_open, 2),
                "LTP": round(curr_ltp, 2),
                "Green %": round(curr_green_pct, 2),
                "Chg vs Prev Close %": round(chg_from_prev_close, 2),
                "Reclaimed Prev Close": "✅ होय" if reclaimed_prev_close else "⏳ नाही",
                "EMA 20": round(ema_20, 2),
                "EMA 50": round(ema_50, 2),
                "Prev Period": str(prev_c["ym"]),
            }, True

        else:
            if df.iloc[-1]["dt"].date() >= today_date and len(df) >= 2:
                hist_df = df.iloc[:-1].copy().reset_index(drop=True)
            else:
                hist_df = df

            if len(hist_df) < 55:
                return None, True

            prev = hist_df.iloc[-1]
            prev_open, prev_close = float(prev["open"]), float(prev["close"])
            was_red_yesterday = prev_close < prev_open
            is_green_today = float(today_ltp) > float(today_open)

            if not (was_red_yesterday and is_green_today):
                return None, True

            reclaimed_prev_close = float(today_ltp) > prev_close
            if require_reclaim and not reclaimed_prev_close:
                return None, True

            closes = pd.concat([hist_df["close"], pd.Series([float(today_ltp)])], ignore_index=True)
            ema_20 = float(compute_ema(closes, 20).iloc[-1])
            ema_50 = float(compute_ema(closes, 50).iloc[-1])

            if apply_ema_filter and not (float(today_ltp) > ema_50 and ema_20 >= ema_50 * 0.99):
                return None, True

            chg_from_prev_close = ((float(today_ltp) - prev_close) / prev_close * 100.0) if prev_close else 0.0
            intraday_chg = ((float(today_ltp) - float(today_open)) / float(today_open) * 100.0) if today_open else 0.0
            tag = "F&O" if sym in fno_set else "Nifty 500"

            return {
                "Stock": sym,
                "Category": tag,
                "Timeframe": "1 Day",
                "Prev Close": round(prev_close, 2),
                "Curr Open": round(float(today_open), 2),
                "LTP": round(float(today_ltp), 2),
                "Green %": round(intraday_chg, 2),
                "Chg vs Prev Close %": round(chg_from_prev_close, 2),
                "Reclaimed Prev Close": "✅ होय" if reclaimed_prev_close else "⏳ नाही",
                "EMA 20": round(ema_20, 2),
                "EMA 50": round(ema_50, 2),
                "Prev Period": prev["dt"].strftime("%Y-%m-%d"),
            }, True

    with ThreadPoolExecutor(max_workers=6) as ex:
        futures = {ex.submit(_check_one, s): s for s in stock_list}
        for fut in as_completed(futures):
            try:
                res, ok = fut.result()
                if ok:
                    data_ok += 1
                if res is not None:
                    results.append(res)
            except Exception:
                continue

    diag = f"Timeframe: {timeframe} | एकूण तपासलेले: {len(stock_list)} | Fyers डेटा: {data_ok} | Pullback सापडलेले: {len(results)}"
    if not results:
        return pd.DataFrame(), diag
    df_out = pd.DataFrame(results).sort_values(by="Green %", ascending=False).reset_index(drop=True)
    return df_out, diag

# ---------------------------------------------------------------------------
# 15. HEADER & FYERS DAILY AUTO-LOGIN (LINK ALREADY GENERATED)
# ---------------------------------------------------------------------------
st.title("📊 भारत मार्केट — SMF + MTF Order Block Screener")

if st.session_state.get("auto_alert_enabled", True) and AUTOREFRESH_AVAILABLE:
    st_autorefresh(interval=15 * 60 * 1000, key="auto_scan_15m_refresh")

if (
    not st.session_state.get("fyers_auth_url")
    and st.session_state.get("fyers_client_id")
    and st.session_state.get("fyers_secret_key")
    and st.session_state.get("fyers_redirect_uri")
):
    try:
        st.session_state["fyers_auth_url"] = generate_fyers_login_url(
            st.session_state["fyers_client_id"],
            st.session_state["fyers_secret_key"],
            st.session_state["fyers_redirect_uri"],
        )
    except Exception:
        pass

fyers = get_fyers_client()
if fyers is not None:
    st.success(f"✅ आजचा ({today_str()}) Fyers Access Token सक्रिय आहे! (आज दिवसभर पुन्हा लॉगिन करण्याची गरज नाही)")
else:
    st.warning("⚠️ Fyers Access Token सेट नाही. खालील लिंकवरून दिवसातून एकदाच लॉगिन करा.")

with st.expander("🔑 Fyers Daily Auto-Login & API Settings", expanded=(fyers is None)):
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

    if st.session_state.get("fyers_auth_url"):
        st.markdown(f"👉 **[येथे क्लिक करून Fyers मध्ये लॉगिन करा (ऑटो-जनरेटेड लिंक)]({st.session_state['fyers_auth_url']})**")
        st.code(st.session_state["fyers_auth_url"], language=None)
    elif st.button("🔗 Fyers Login Link तयार करा"):
        cid = st.session_state["fyers_client_id"].strip()
        sec = st.session_state["fyers_secret_key"].strip()
        ruri = st.session_state["fyers_redirect_uri"].strip()
        if cid and sec and ruri and FYERS_SDK_AVAILABLE:
            try:
                st.session_state["fyers_auth_url"] = generate_fyers_login_url(cid, sec, ruri)
                st.rerun()
            except Exception as e:
                st.error(f"Login Link एरर: {e}")
        else:
            st.error("कृपया Client ID, Secret Key आणि Redirect URI भरा.")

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
        else:
            tok, msg = exchange_auth_code_for_token(cid, sec, ruri, code_val)
            if tok:
                st.session_state["fyers_access_token"] = tok
                save_daily_token(tok)
                st.success("✅ Access Token आज दिवसभरासाठी सेव्ह झाला!")
                st.rerun()
            else:
                st.error(f"Token एरर: {msg}")

st.subheader("🌐 Global Markets Performance (यादी)")
gm_df = fetch_global_markets()
st.dataframe(gm_df, use_container_width=True, hide_index=True)

n500_list, fno_list, n500_non_fno, n500_df, fno_df, n500_file, fno_file = get_universes()
combined_fno_n500 = sorted(list(set(fno_list) | set(n500_list)))
st.caption(
    f"Nifty 500 ({n500_file or 'fallback'}): {len(n500_list)} | "
    f"F&O ({fno_file or 'fallback'} + नवीन 7): {len(fno_list)} | "
    f"Nifty 500 (F&O वगळून): {len(n500_non_fno)} | एकूण: {len(combined_fno_n500)}"
)

with st.expander("📥 स्वच्छ व समान Format मधील CSV फाईल्स डाउनलोड करा (symbol,sector)"):
    st.caption("खालील दोन्ही CSV फाईल्स `symbol,sector` या समान कॉमा-सेपरेटेड फॉरमॅटमध्ये आहेत. येथून डाउनलोड करून GitHub वर थेट रिप्लेस करा.")
    dc1, dc2 = st.columns(2)
    with dc1:
        st.download_button(
            label=f"⬇️ Updated fno_stocks.csv ({len(fno_df)} स्टॉक्स)",
            data=fno_df.to_csv(index=False).encode("utf-8"),
            file_name="fno_stocks.csv",
            mime="text/csv",
        )
    with dc2:
        st.download_button(
            label=f"⬇️ Fixed nifty500_stocks.csv ({len(n500_df)} स्टॉक्स)",
            data=n500_df.to_csv(index=False).encode("utf-8"),
            file_name="nifty500_stocks.csv",
            mime="text/csv",
        )

# ---------------------------------------------------------------------------
# 16. VERTICALLY STACKED TABS (6 TABS)
# ---------------------------------------------------------------------------
TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (15m Live + Candlestick)",
    "2️⃣ FnO Stocks (15m Auto Scan + S/R + OI Chg + Telegram)",
    "3️⃣ Nifty 500 Stocks (15m Auto Scan + S/R + Telegram)",
    "4️⃣ Daily Timeframe Scan (3:15 ते 3:25 PM — F&O + Nifty 500)",
    "5️⃣ सोमवार ते शनिवार लाईव्ह न्यूज आणि स्टॉक परिणाम",
    "6️⃣ रेड + ग्रीन Pullback (1 Day / 1 Month — Live)",
]
selected_tab = st.radio("विभाग निवडा:", TAB_OPTIONS, index=1, label_visibility="collapsed")
st.divider()

current_time_ist = now_ist()
current_slot_15m = f"{current_time_ist.strftime('%Y-%m-%d %H:')}{(current_time_ist.minute // 15) * 15:02d}"
is_t4_window = (current_time_ist.hour == 15 and 15 <= current_time_ist.minute <= 25)

# ---------------------------------------------------------------------------
# TAB 1: NIFTY & BANKNIFTY 15M LIVE
# ---------------------------------------------------------------------------
if selected_tab == TAB_OPTIONS[0]:
    st.subheader("1️⃣ Nifty & BankNifty (15m Live + Candlestick)")
    if st.button("🔍 Nifty & BankNifty तपासा"):
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            st.session_state["last_fyers_error"] = ""
            rows = []
            for name, sym in [("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]:
                df = fetch_fyers_history_df(fyers, sym, resolution="15", days_back=7)
                df_c = get_last_closed_candle_df(df, 15)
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
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
            if st.session_state.get("last_fyers_error"):
                st.error(f"Fyers API Error: {st.session_state['last_fyers_error']}")

# ---------------------------------------------------------------------------
# TAB 2: F&O STOCKS (15m CLOSED-CANDLE AUTO SCAN + OI CHG + TELEGRAM)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[1]:
    st.subheader("2️⃣ FnO Stocks — 15 मिनिटे क्लोज्ड-कॅन्डल ऑटो स्कॅनर")
    st.caption(f"ऑटो स्कॅन स्लॉट: {current_slot_15m} IST | एकूण स्टॉक्स: {len(fno_list)} (पूर्ण F&O + नवीन 7) | S/R, वाढते Volume व फॉल्स ब्रेकआउट फिल्टर सक्रिय.")

    auto_run_t2 = fyers is not None and st.session_state["last_scan_slot_t2"] != current_slot_15m
    manual_t2 = st.button("🚀 आता मॅन्युअल FnO 15m स्कॅन करा (नो Telegram अलर्ट)")

    if auto_run_t2 or manual_t2:
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            is_auto = bool(auto_run_t2 and not manual_t2)
            with st.spinner("FnO स्टॉक्सचे 15m क्लोज्ड-कॅन्डल स्कॅनिंग सुरू आहे..."):
                df_res, diag = run_fast_15m_scan(
                    fyers, fno_list, is_fno=True, send_tg=is_auto, tab_label="FnO 15m"
                )
                st.session_state["t2_results_df"] = df_res
                st.session_state["t2_diag"] = diag
                if is_auto:
                    st.session_state["last_scan_slot_t2"] = current_slot_15m

    if st.session_state.get("t2_diag"):
        st.caption(st.session_state["t2_diag"])
    if st.session_state.get("last_fyers_error"):
        st.error(f"Fyers API Error: {st.session_state['last_fyers_error']}")

    df_t2 = st.session_state["t2_results_df"]
    if not df_t2.empty:
        st.success(f"✅ {len(df_t2)} FnO स्टॉक्स सापडले (उतरत्या क्रमाने).")
        st.dataframe(df_t2, use_container_width=True, hide_index=True)
    else:
        st.info("सध्या या 15m क्लोज्ड-कॅन्डल स्लॉटमध्ये अटी पूर्ण करणारा कोणताही FnO स्टॉक आढळला नाही.")

# ---------------------------------------------------------------------------
# TAB 3: NIFTY 500 STOCKS (15m CLOSED-CANDLE AUTO SCAN + TELEGRAM)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("3️⃣ Nifty 500 Stocks — 15 मिनिटे क्लोज्ड-कॅन्डल ऑटो स्कॅनर")
    st.caption(f"ऑटो स्कॅन स्लॉट: {current_slot_15m} IST | एकूण स्टॉक्स: {len(n500_non_fno)} (पूर्ण Nifty 500 non-F&O) | S/R, वाढते Volume व फॉल्स ब्रेकआउट फिल्टर सक्रिय.")

    auto_run_t3 = fyers is not None and st.session_state["last_scan_slot_t3"] != current_slot_15m
    manual_t3 = st.button("🚀 आता मॅन्युअल Nifty 500 15m स्कॅन करा (नो Telegram अलर्ट)")

    if auto_run_t3 or manual_t3:
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            is_auto = bool(auto_run_t3 and not manual_t3)
            with st.spinner("Nifty 500 स्टॉक्सचे 15m क्लोज्ड-कॅन्डल स्कॅनिंग सुरू आहे..."):
                df_res, diag = run_fast_15m_scan(
                    fyers, n500_non_fno, is_fno=False, send_tg=is_auto, tab_label="Nifty 500 15m"
                )
                st.session_state["t3_results_df"] = df_res
                st.session_state["t3_diag"] = diag
                if is_auto:
                    st.session_state["last_scan_slot_t3"] = current_slot_15m

    if st.session_state.get("t3_diag"):
        st.caption(st.session_state["t3_diag"])
    if st.session_state.get("last_fyers_error"):
        st.error(f"Fyers API Error: {st.session_state['last_fyers_error']}")

    df_t3 = st.session_state["t3_results_df"]
    if not df_t3.empty:
        st.success(f"✅ {len(df_t3)} Nifty 500 स्टॉक्स सापडले (उतरत्या क्रमाने).")
        st.dataframe(df_t3, use_container_width=True, hide_index=True)
    else:
        st.info("सध्या या 15m क्लोज्ड-कॅन्डल स्लॉटमध्ये अटी पूर्ण करणारा कोणताही Nifty 500 स्टॉक आढळला नाही.")

# ---------------------------------------------------------------------------
# TAB 4: DAILY TIMEFRAME SCAN (3:15 PM - 3:25 PM IST)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[3]:
    st.subheader("4️⃣ Daily Timeframe Scan (3:15 PM ते 3:25 PM IST — F&O + Nifty 500)")
    st.caption("हा स्कॅन दररोज 3:15 ते 3:25 या वेळेत ऑटोमॅटिक चालून उद्याच्या संभाव्य हालचालींचा अंदाज दाखवतो.")

    auto_run_t4 = fyers is not None and is_t4_window and st.session_state["last_scan_date_t4"] != today_str()
    manual_t4 = st.button("🔍 आता Daily Timeframe स्कॅन चालवा")

    if auto_run_t4 or manual_t4:
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            with st.spinner("F&O + Nifty 500 चे Daily Timeframe विश्लेषण सुरू आहे..."):
                df_res, diag = scan_daily_315_325(fyers, combined_fno_n500, set(fno_list))
                st.session_state["t4_results_df"] = df_res
                st.session_state["t4_diag"] = diag
                if auto_run_t4:
                    st.session_state["last_scan_date_t4"] = today_str()

    if st.session_state.get("t4_diag"):
        st.caption(st.session_state["t4_diag"])
    if st.session_state.get("last_fyers_error"):
        st.error(f"Fyers API Error: {st.session_state['last_fyers_error']}")

    df_t4 = st.session_state["t4_results_df"]
    if not df_t4.empty:
        st.success(f"✅ {len(df_t4)} स्टॉक्स Daily Timeframe वर निवडले गेले!")
        st.dataframe(df_t4, use_container_width=True, hide_index=True)
    else:
        st.info("3:15 ते 3:25 या वेळेत ऑटो स्कॅन होईल किंवा वरचे बटण दाबून आत्ताच तपासा.")

# ---------------------------------------------------------------------------
# TAB 5: MON-SAT LIVE NEWS & STOCK IMPACT TABLE (STOCK -> IMPACT -> NEWS)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[4]:
    st.subheader("5️⃣ सोमवार ते शनिवार लाईव्ह न्यूज आणि स्टॉक परिणाम")
    st.caption("ताज्या बातम्यांनुसार कोणत्या स्टॉकवर सकारात्मक किंवा नकारात्मक परिणाम होऊ शकतो हे खालील टेबलमध्ये दिसेल.")

    detected_stocks = []
    for k in ["t2_results_df", "t3_results_df", "t4_results_df", "t6_pullback_df"]:
        tmp_df = st.session_state.get(k, pd.DataFrame())
        if isinstance(tmp_df, pd.DataFrame) and not tmp_df.empty and "Stock" in tmp_df.columns:
            detected_stocks.extend(tmp_df["Stock"].dropna().astype(str).tolist())
    detected_stocks = list(dict.fromkeys(detected_stocks))

    if st.button("📰 लाईव्ह न्यूज आणि स्टॉक परिणाम आणा"):
        with st.spinner("बातम्या व परिणाम शोधत आहे..."):
            st.session_state["t5_news_df"] = fetch_mon_sat_news_table(detected_stocks)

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
        st.info("बातम्या पाहण्यासाठी वरचे 'लाईव्ह न्यूज आणि स्टॉक परिणाम आणा' बटण दाबा.")

# ---------------------------------------------------------------------------
# TAB 6: RED + GREEN PULLBACK SCANNER (1 DAY / 1 MONTH — LIVE)
# ---------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[5]:
    st.subheader("6️⃣ रेड + ग्रीन Pullback (1 Day / 1 Month — Live)")
    st.caption("मागील कॅन्डल रेड (Prev Close < Prev Open) आणि चालू कॅन्डल ग्रीन (LTP > Curr Open) असलेले स्टॉक्स शोधा — 1 Day किंवा 1 Month पर्यायाने.")

    col_tf, col_u, col_f1, col_f2 = st.columns(4)
    with col_tf:
        tf_choice = st.selectbox(
            "Timeframe निवडा:",
            ["1 Day", "1 Month"],
            index=0,
        )
    with col_u:
        universe_choice = st.selectbox(
            "कोणती यादी स्कॅन करायची?",
            ["F&O Stocks", "Nifty 500 Stocks", "F&O + Nifty 500 (एकत्र)"],
            index=0,
        )
    with col_f1:
        apply_ema_filter = st.checkbox("EMA Trend Filter (LTP > EMA50 & EMA20 ≥ EMA50×0.99)", value=True)
    with col_f2:
        require_reclaim = st.checkbox("फक्त मागील Close च्या वर असलेले (Reclaimed)", value=False)

    if universe_choice == "F&O Stocks":
        target_list = fno_list
    elif universe_choice == "Nifty 500 Stocks":
        target_list = n500_list
    else:
        target_list = combined_fno_n500

    if st.button(f"🚀 Pullback स्टॉक्स स्कॅन करा ({tf_choice})"):
        if fyers is None:
            st.error("कृपया आधी Fyers Access Token सेट करा.")
        else:
            with st.spinner(f"{len(target_list)} स्टॉक्सवर {tf_choice} Pullback स्कॅन सुरू आहे (History + Live Quotes)..."):
                df_t6, diag_t6 = scan_yesterday_red_today_green_pullback(
                    fyers,
                    target_list,
                    set(fno_list),
                    timeframe=tf_choice,
                    apply_ema_filter=apply_ema_filter,
                    require_reclaim=require_reclaim,
                )
                st.session_state["t6_pullback_df"] = df_t6
                st.session_state["t6_diag"] = diag_t6

    if st.session_state.get("t6_diag"):
        st.caption(st.session_state["t6_diag"])
    if st.session_state.get("last_fyers_error"):
        st.error(f"Fyers API Error: {st.session_state['last_fyers_error']}")

    df_t6_show = st.session_state.get("t6_pullback_df", pd.DataFrame())
    if not df_t6_show.empty:
        st.success(f"✅ {len(df_t6_show)} Pullback स्टॉक्स सापडले ({tf_choice})!")
        st.dataframe(df_t6_show, use_container_width=True, hide_index=True)
    else:
        st.info("रिझल्ट पाहण्यासाठी वरचे '🚀 Pullback स्टॉक्स स्कॅन करा' बटण दाबा.")
