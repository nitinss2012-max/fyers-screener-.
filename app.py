import io
import json
import os
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone, time as dt_time
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urlparse

import pandas as pd
import requests
import streamlit as st
from fyers_apiv3 import fyersModel

st.set_page_config(page_title="भारत मार्केट", page_icon="📊", layout="wide")

# Mobile-friendly compact headings, vertical stacked tabs, no screen dimming
st.markdown(
    """
    <style>
    [data-stale="true"],
    .stApp [data-stale="true"],
    div[data-testid="stVerticalBlock"] [data-stale="true"],
    div[data-testid="stAppViewBlockContainer"] {
        opacity: 1 !important;
        filter: none !important;
        transition: none !important;
    }
    .stApp h1 { font-size: 1.30rem !important; line-height: 1.3 !important; margin-bottom: 0.30rem !important; }
    .stApp h2 { font-size: 1.10rem !important; line-height: 1.3 !important; margin-bottom: 0.25rem !important; }
    .stApp h3 { font-size: 0.98rem !important; line-height: 1.25 !important; margin-bottom: 0.20rem !important; }
    .stApp h4 { font-size: 0.90rem !important; line-height: 1.25 !important; margin-bottom: 0.18rem !important; }

    div[data-testid="stRadio"] > div[role="radiogroup"] {
        display: flex;
        flex-direction: column;
        gap: 6px;
        width: 100%;
    }
    div[data-testid="stRadio"] > div[role="radiogroup"] > label {
        background-color: rgba(128, 128, 128, 0.08);
        border: 1px solid rgba(128, 128, 128, 0.22);
        border-radius: 8px;
        padding: 8px 14px;
        width: 100%;
        cursor: pointer;
        transition: all 0.15s ease;
    }
    div[data-testid="stRadio"] > div[role="radiogroup"] > label:hover {
        border-color: #ff4b4b;
        background-color: rgba(255, 75, 75, 0.08);
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    "<div style='font-size:1.25rem; font-weight:700; margin-bottom:0.25rem;'>📊 भारत मार्केट — SMF + MTF Order Block Screener</div>",
    unsafe_allow_html=True,
)

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
ALERT_STATE_FILE = "bg_alerts_state.json"
DEFAULT_REDIRECT_URI = "https://trade.fyers.in/api-login/redirect-uri/index.html"

GLOBAL_MARKETS = [
    ("Dow Jones", "^DJI", "US Equity"),
    ("Nasdaq", "^IXIC", "US Tech"),
    ("SGX / GIFT Nifty", "^NSEI", "India Proxy"),
    ("Nikkei 225", "^N225", "Asia"),
    ("Gold", "GC=F", "Commodity"),
    ("Crude Oil", "CL=F", "Commodity"),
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

HIGH_IMPACT_KEYWORDS = {
    "Order Win / Contract": (["order", "wins", "won", "bagged", "contract", "mou", "partnership", "deal", "awarded"], 3),
    "Results / Earnings": (["q1", "q2", "q3", "q4", "profit", "revenue", "ebitda", "results", "earnings", "margin", "guidance"], 3),
    "USFDA / SEBI / RBI": (["usfda", "sebi", "rbi", "approval", "approved", "clearance", "penalty", "fine", "notice", "raid", "probe", "ban", "show cause"], 4),
    "Corporate Action / M&A": (["dividend", "bonus", "buyback", "split", "acquisition", "acquire", "merger", "demerger", "stake buy", "fund raise", "qip"], 3),
    "Brokerage Rating": (["upgrade", "downgrade", "target raised", "target cut", "outperform", "buy rating", "sell rating", "overweight", "underweight"], 2),
    "Management / Governance": (["resign", "resignation", "ceo", "cfo", "md", "appointed", "fraud", "default", "fire"], 3),
}

BLOCKED_SOURCES = ["upstox", "groww", "angelone", "5paisa", "zerodha", "icicidirect", "hdfcsec"]


# ==============================================================================
# STORE, AUTH & TELEGRAM NOTIFICATIONS (PRESERVED FROM EXISTING SETUP)
# ==============================================================================
def load_store():
    data = {
        "client_id": st.secrets.get("FYERS_CLIENT_ID", "") if "FYERS_CLIENT_ID" in st.secrets else "",
        "secret_key": st.secrets.get("FYERS_SECRET_KEY", "") if "FYERS_SECRET_KEY" in st.secrets else "",
        "redirect_uri": st.secrets.get("FYERS_REDIRECT_URI", DEFAULT_REDIRECT_URI) if "FYERS_REDIRECT_URI" in st.secrets else DEFAULT_REDIRECT_URI,
        "access_token": "",
        "token_date": "",
        "telegram_bot_token": st.secrets.get("TELEGRAM_BOT_TOKEN", "") if "TELEGRAM_BOT_TOKEN" in st.secrets else "",
        "telegram_chat_id": st.secrets.get("TELEGRAM_CHAT_ID", "") if "TELEGRAM_CHAT_ID" in st.secrets else "",
        "ntfy_topic": st.secrets.get("NTFY_TOPIC", "") if "NTFY_TOPIC" in st.secrets else "",
        "bg_worker_enabled": True,
    }
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                for k in data.keys():
                    if k in saved and saved[k] not in ("", None):
                        data[k] = saved[k]
        except Exception:
            pass
    return data


def save_store(
    client_id, secret_key, redirect_uri, access_token, token_date,
    telegram_bot_token="", telegram_chat_id="", ntfy_topic="", bg_worker_enabled=True,
):
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "client_id": client_id.strip(),
            "secret_key": secret_key.strip(),
            "redirect_uri": redirect_uri.strip(),
            "access_token": access_token.strip(),
            "token_date": token_date,
            "telegram_bot_token": telegram_bot_token.strip(),
            "telegram_chat_id": telegram_chat_id.strip(),
            "ntfy_topic": ntfy_topic.strip(),
            "bg_worker_enabled": bool(bg_worker_enabled),
        }, f)


def extract_auth_code(raw_input):
    text = raw_input.strip()
    if "auth_code=" in text:
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
        if "auth_code" in qs and qs["auth_code"]:
            return qs["auth_code"][0].strip()
        return text.split("auth_code=", 1)[1].split("&", 1)[0].strip()
    return text


def send_telegram_alert(bot_token, chat_id, message):
    if not bot_token or not chat_id:
        return False, "Telegram Bot Token किंवा Chat ID दिलेला नाही."
    try:
        url = f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage"
        resp = requests.post(
            url,
            json={
                "chat_id": chat_id.strip(),
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=10,
        )
        if resp.status_code == 200 and resp.json().get("ok"):
            return True, "Sent"
        return False, resp.text
    except Exception as e:
        return False, str(e)


def send_mobile_push_alert(ntfy_topic, title, message):
    if not ntfy_topic:
        return False, "ntfy Topic दिलेला नाही."
    try:
        clean_topic = ntfy_topic.strip().replace("https://ntfy.sh/", "").strip("/")
        resp = requests.post(
            f"https://ntfy.sh/{clean_topic}",
            data=message.encode("utf-8"),
            headers={"Title": title.encode("utf-8"), "Priority": "high", "Tags": "chart_with_upwards_trend"},
            timeout=10,
        )
        if resp.status_code in (200, 204):
            return True, "Sent"
        return False, resp.text
    except Exception as e:
        return False, str(e)


def load_alert_state():
    today_key = datetime.now(IST).strftime("%Y-%m-%d")
    default_state = {"date": today_key, "sent_keys": [], "alerts": [], "last_bg_run": ""}
    if os.path.exists(ALERT_STATE_FILE):
        try:
            with open(ALERT_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("date") == today_key:
                    data.setdefault("sent_keys", [])
                    data.setdefault("alerts", [])
                    data.setdefault("last_bg_run", "")
                    return data
        except Exception:
            pass
    return default_state


def save_alert_state(state):
    with open(ALERT_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


def dispatch_unique_notification(dedup_key, tg_token, tg_chat_id, ntfy_topic, tg_html, push_title, push_body, alert_row, sent_set, state):
    if dedup_key in sent_set:
        return False
    send_telegram_alert(tg_token, tg_chat_id, tg_html)
    send_mobile_push_alert(ntfy_topic, push_title, push_body)
    sent_set.add(dedup_key)
    state["alerts"].insert(0, alert_row)
    state["alerts"] = state["alerts"][:120]
    return True


# ==============================================================================
# STOCK UNIVERSE (NIFTY 500 MINUS F&O)
# ==============================================================================
def load_stock_universe(csv_path: str) -> list:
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
            ("RELIANCE", "Oil & Gas"), ("TCS", "IT"), ("SUNPHARMA", "Pharma"),
            ("CIPLA", "Pharma"), ("ALKEM", "Pharma"), ("RADICO", "Consumer Goods"),
        ]

    for raw_sym, sector in rows:
        sym_clean = str(raw_sym).strip().upper()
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


# ==============================================================================
# NSE POST-MARKET DELIVERY CSV AUTO-FETCHER
# ==============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_nse_delivery_csv(target_date_str: str):
    """
    Auto-fetches NSE Security-wise Deliverable Positions (sec_bhavdata_full_DDMMYYYY.csv)
    for post-market analysis. Falls back up to 5 previous days (weekends/holidays).
    Returns: (dict_symbol_to_delivery_pct, used_date_str, source_note)
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Referer": "https://www.nseindia.com/all-reports",
        "Accept-Language": "en-US,en;q=0.9",
    }
    base_dt = datetime.strptime(target_date_str, "%Y-%m-%d")
    session = requests.Session()
    try:
        session.get("https://www.nseindia.com", headers=headers, timeout=8)
    except Exception:
        pass

    for offset in range(0, 6):
        dt = base_dt - timedelta(days=offset)
        if dt.weekday() >= 5:
            continue
        dmy = dt.strftime("%d%m%Y")
        candidate_urls = [
            f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{dmy}.csv",
            f"https://archives.nseindia.com/products/content/sec_bhavdata_full_{dmy}.csv",
        ]
        for url in candidate_urls:
            try:
                r = session.get(url, headers=headers, timeout=12)
                if r.status_code != 200 or len(r.content) < 200:
                    continue
                df_nse = pd.read_csv(io.StringIO(r.content.decode("utf-8", errors="ignore")))
                df_nse.columns = [str(c).strip().upper() for c in df_nse.columns]
                sym_col = next((c for c in ["SYMBOL", "TCKR_SYMB", "SECURITY"] if c in df_nse.columns), None)
                deliv_col = next((c for c in ["DELIV_PER", "DELIV_PCT", "DELIVERY_PER"] if c in df_nse.columns), None)
                series_col = "SERIES" if "SERIES" in df_nse.columns else None
                if not sym_col or not deliv_col:
                    continue
                if series_col:
                    df_nse = df_nse[df_nse[series_col].astype(str).str.strip() == "EQ"]
                deliv_map = {}
                for _, row in df_nse.iterrows():
                    sym = str(row[sym_col]).strip().upper()
                    try:
                        val = float(str(row[deliv_col]).replace("%", "").strip())
                        deliv_map[sym] = round(val, 2)
                    except Exception:
                        continue
                if deliv_map:
                    return deliv_map, dt.strftime("%Y-%m-%d"), f"NSE CSV ({dt.strftime('%d-%b-%Y')})"
            except Exception:
                continue
    return {}, "", "NSE CSV Auto-Fetch उपलब्ध नाही (fallback volume/RVOL वापरले)"


# ==============================================================================
# GLOBAL MARKETS PERFORMANCE (BEFORE TABS)
# ==============================================================================
@st.cache_data(ttl=300, show_spinner=False)
def fetch_global_markets_performance():
    headers = {"User-Agent": "Mozilla/5.0"}
    rows = []
    for name, ticker, category in GLOBAL_MARKETS:
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?range=5d&interval=1d"
            r = requests.get(url, headers=headers, timeout=6)
            if r.status_code != 200:
                continue
            res = r.json().get("chart", {}).get("result", [])
            if not res:
                continue
            meta = res[0].get("meta", {})
            price = float(meta.get("regularMarketPrice") or 0.0)
            prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0.0)
            closes = [c for c in res[0].get("indicators", {}).get("quote", [{}])[0].get("close", []) if c is not None]
            if len(closes) >= 2:
                price = float(closes[-1])
                prev = float(closes[-2])
            if price > 0 and prev > 0:
                chg = price - prev
                chg_pct = (chg / prev) * 100.0
                status = "🟢 Bullish" if chg_pct > 0.15 else ("🔴 Bearish" if chg_pct < -0.15 else "🟡 Flat")
                rows.append({
                    "Market": name,
                    "Category": category,
                    "LTP": round(price, 2),
                    "Change": round(chg, 2),
                    "Change_%": round(chg_pct, 2),
                    "Status": status,
                })
        except Exception:
            continue
    return pd.DataFrame(rows)


# ==============================================================================
# MARKET DATA FETCHERS (FYERS + FAST ZERO-QUOTA YAHOO FALLBACK)
# ==============================================================================
def get_candles(fyers, symbol, resolution, days_back, end_dt=None):
    end_date = end_dt if end_dt is not None else datetime.now(IST)
    start_date = end_date - timedelta(days=days_back)
    data = {
        "symbol": symbol,
        "resolution": resolution,
        "date_format": "1",
        "range_from": start_date.strftime("%Y-%m-%d"),
        "range_to": end_date.strftime("%Y-%m-%d"),
        "cont_flag": "1",
    }
    for attempt in range(2):
        try:
            res = fyers.history(data=data)
            if res.get("s") == "ok" and "candles" in res and len(res["candles"]) > 0:
                df = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
                df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
                return df
            msg_low = str(res.get("message", "")).lower()
            if ("rate" in msg_low or "limit" in msg_low or "many" in msg_low) and attempt == 0:
                time.sleep(0.35)
                continue
            break
        except Exception:
            if attempt == 0:
                time.sleep(0.25)
    return pd.DataFrame()


@st.cache_data(ttl=600, show_spinner=False)
def fetch_yahoo_df(short_symbol: str, range_str: str = "6mo", interval: str = "1d"):
    try:
        ticker = f"{short_symbol}.NS"
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?range={range_str}&interval={interval}"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=7)
        if r.status_code != 200:
            return pd.DataFrame()
        res = r.json().get("chart", {}).get("result", [])
        if not res:
            return pd.DataFrame()
        ts = res[0].get("timestamp", [])
        q = res[0].get("indicators", {}).get("quote", [{}])[0]
        if not ts or not q:
            return pd.DataFrame()
        df = pd.DataFrame({
            "timestamp": ts,
            "open": q.get("open", []),
            "high": q.get("high", []),
            "low": q.get("low", []),
            "close": q.get("close", []),
            "volume": q.get("volume", []),
        }).dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
        if df.empty:
            return pd.DataFrame()
        df["volume"] = df["volume"].fillna(0.0)
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
        return df
    except Exception:
        return pd.DataFrame()


def fetch_yahoo_daily_df(short_symbol: str, range_str: str = "6mo"):
    return fetch_yahoo_df(short_symbol, range_str=range_str, interval="1d")


# ==============================================================================
# TECHNICAL INDICATORS: SMF + MTF + VWAP + CONSOLIDATION + BULLISH PATTERNS
# ==============================================================================
def compute_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    return (100 - (100 / (1 + rs))).fillna(50.0)


def compute_session_vwap(df: pd.DataFrame) -> pd.Series:
    if df is None or df.empty:
        return pd.Series(dtype=float)
    d = df.copy().sort_values("datetime").reset_index(drop=True)
    d["date_key"] = d["datetime"].dt.date
    tp = (d["high"] + d["low"] + d["close"]) / 3.0
    pv = tp * d["volume"]
    cum_pv = pv.groupby(d["date_key"]).cumsum()
    cum_vol = d["volume"].groupby(d["date_key"]).cumsum().replace(0, float("nan"))
    vwap = (cum_pv / cum_vol).ffill().fillna(d["close"])
    return vwap


def detect_bullish_candlestick_any(df: pd.DataFrame):
    """Detects ANY major bullish candlestick pattern on the latest bar."""
    if df is None or len(df) < 3:
        return None
    c0 = df.iloc[-1]
    c1 = df.iloc[-2]
    c2 = df.iloc[-3]

    o0, h0, l0, cl0 = float(c0["open"]), float(c0["high"]), float(c0["low"]), float(c0["close"])
    o1, h1, l1, cl1 = float(c1["open"]), float(c1["high"]), float(c1["low"]), float(c1["close"])
    o2, h2, l2, cl2 = float(c2["open"]), float(c2["high"]), float(c2["low"]), float(c2["close"])

    rng0 = h0 - l0
    if rng0 <= 0:
        return None
    body0 = abs(cl0 - o0)
    body1 = abs(cl1 - o1)
    body2 = abs(cl2 - o2)
    upper_wick0 = h0 - max(o0, cl0)
    lower_wick0 = min(o0, cl0) - l0
    close_pos0 = (cl0 - l0) / rng0

    patterns = []
    if cl0 > o0 and (body0 / rng0) >= 0.72 and close_pos0 >= 0.80:
        patterns.append("Bullish Marubozu")
    if cl1 < o1 and cl0 > o0 and o0 <= cl1 * 1.003 and cl0 >= o1 * 0.997 and body0 >= body1 * 0.90:
        patterns.append("Bullish Engulfing")
    if body0 > 0 and lower_wick0 >= max(body0 * 1.8, rng0 * 0.45) and upper_wick0 <= rng0 * 0.25 and close_pos0 >= 0.55:
        patterns.append("Hammer")
    elif body0 > 0 and upper_wick0 >= max(body0 * 1.8, rng0 * 0.45) and lower_wick0 <= rng0 * 0.25 and cl0 > o0:
        patterns.append("Inverted Hammer")
    mid1 = (o1 + cl1) / 2.0
    if cl1 < o1 and cl0 > o0 and o0 < cl1 and cl0 > mid1 and cl0 < o1:
        patterns.append("Piercing Line")
    mid2 = (o2 + cl2) / 2.0
    if cl2 < o2 and body1 <= body2 * 0.50 and cl0 > o0 and cl0 > mid2:
        patterns.append("Morning Star")
    if len(df) >= 4:
        c3 = df.iloc[-4]
        if float(c3["close"]) > float(c3["open"]) and cl1 > o1 and cl0 > o0 and (cl0 > cl1 > float(c3["close"])):
            patterns.append("Three White Soldiers")
    if not patterns and cl0 > o0 and close_pos0 >= 0.65:
        patterns.append("Bullish Breakout Bar")

    return ", ".join(patterns[:2]) if patterns else None


def check_consolidation_bullish_breakout(df: pd.DataFrame, lookback: int = 8, max_range_pct: float = 2.2):
    if df is None or len(df) < lookback + 2:
        return False, None
    box = df.iloc[-(lookback + 1):-1]
    box_high = float(box["high"].max())
    box_low = float(box["low"].min())
    if box_low <= 0:
        return False, None
    range_pct = ((box_high - box_low) / box_low) * 100.0
    curr_close = float(df["close"].iloc[-1])
    prev_close = float(df["close"].iloc[-2])
    is_consolidated = range_pct <= max_range_pct
    is_breakout = (curr_close > box_high) and (prev_close <= box_high * 1.004)
    if is_consolidated and is_breakout:
        return True, round(range_pct, 2)
    return False, round(range_pct, 2)


def detect_candlestick_pattern(df: pd.DataFrame):
    if df is None or len(df) < 3:
        return None, None
    c0, c1 = df.iloc[-2], df.iloc[-1]
    o0, h0, l0, cl0 = float(c0["open"]), float(c0["high"]), float(c0["low"]), float(c0["close"])
    o1, h1, l1, cl1 = float(c1["open"]), float(c1["high"]), float(c1["low"]), float(c1["close"])
    rng = h1 - l1
    if rng <= 0:
        return None, None
    body = abs(cl1 - o1)
    prev_body = abs(cl0 - o0)
    upper_wick = h1 - max(o1, cl1)
    lower_wick = min(o1, cl1) - l1
    close_pos = (cl1 - l1) / rng

    if cl0 < o0 and cl1 > o1 and o1 <= cl0 * 1.002 and cl1 >= o0 * 0.998 and body >= prev_body * 0.95:
        return "Bullish", "Bullish Engulfing"
    if body > 0 and lower_wick >= max(body * 2.0, rng * 0.50) and upper_wick <= rng * 0.20 and close_pos >= 0.65:
        return "Bullish", "Hammer"
    if cl1 > o1 and (body / rng) >= 0.72 and close_pos >= 0.80:
        return "Bullish", "Bullish Marubozu"
    if cl0 > o0 and cl1 < o1 and o1 >= cl0 * 0.998 and cl1 <= o0 * 1.002 and body >= prev_body * 0.95:
        return "Bearish", "Bearish Engulfing"
    if body > 0 and upper_wick >= max(body * 2.0, rng * 0.50) and lower_wick <= rng * 0.20 and close_pos <= 0.35:
        return "Bearish", "Shooting Star"
    if cl1 < o1 and (body / rng) >= 0.72 and close_pos <= 0.20:
        return "Bearish", "Bearish Marubozu"
    if len(df) >= 4:
        c_2 = df.iloc[-3]
        o_2, cl_2 = float(c_2["open"]), float(c_2["close"])
        if cl_2 < o_2 and abs(cl0 - o0) <= abs(cl_2 - o_2) * 0.55 and cl1 > o1 and cl1 > (o_2 + cl_2) / 2.0:
            return "Bullish", "Morning Star"
    return None, None


def compute_smf_mtf_indicator(
    df: pd.DataFrame,
    ema_fast: int = 20,
    ema_slow: int = 50,
    vol_mult: float = 1.5,
    lookback: int = 20,
    df_1d_ref: pd.DataFrame = None,
) -> pd.DataFrame:
    if df is None or df.empty or len(df) < max(min(ema_slow, 50), lookback) + 2:
        return pd.DataFrame()
    d = df.copy().sort_values("datetime").reset_index(drop=True)
    d["ema_fast"] = d["close"].ewm(span=ema_fast, adjust=False).mean()
    d["ema_slow"] = d["close"].ewm(span=ema_slow, adjust=False).mean()
    d["bull_ribbon"] = d["ema_fast"] > d["ema_slow"]
    d["prev_high"] = d["high"].shift(1).rolling(lookback).max()
    d["prev_low_lb"] = d["low"].shift(1).rolling(lookback).min()
    d["vol_sma20"] = d["volume"].rolling(20).mean()
    d["vol_ratio"] = (d["volume"] / d["vol_sma20"].replace(0, float("nan"))).fillna(1.0)
    d["vol_spike"] = d["vol_ratio"] > vol_mult
    d["rsi"] = compute_rsi(d["close"], 14)
    d["vwap"] = compute_session_vwap(d)

    if df_1d_ref is not None and not df_1d_ref.empty:
        d1 = df_1d_ref.copy().sort_values("datetime")
        d1["date"] = pd.to_datetime(d1["datetime"]).dt.date
        d1["prev_d_low"] = d1["low"].shift(1)
        d["date"] = pd.to_datetime(d["datetime"]).dt.date
        d = d.merge(d1[["date", "prev_d_low"]], on="date", how="left")
        d["prev_d_low"] = d["prev_d_low"].ffill()
    else:
        d["prev_d_low"] = d["low"].shift(1)

    d["near_ob"] = (
        d["prev_d_low"].notna()
        & (d["low"] <= d["prev_d_low"] * 1.015)
        & (d["close"] >= d["prev_d_low"] * 0.995)
    )
    d["br_signal"] = (d["close"] > d["prev_high"]) & d["bull_ribbon"] & d["vol_spike"]
    d["bear_br"] = (d["close"] < d["prev_low_lb"]) & (~d["bull_ribbon"]) & d["vol_spike"]
    return d


def compute_chart_structure(df: pd.DataFrame):
    if df is None or len(df) < 25:
        return "Insufficient Data", None, None
    c = float(df["close"].iloc[-1])
    ema20 = float(df["close"].ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(df["close"].ewm(span=50, adjust=False).mean().iloc[-1])
    sup = round(float(df["low"].iloc[-21:-1].min()), 2)
    res = round(float(df["high"].iloc[-21:-1].max()), 2)
    if c > ema20 > ema50:
        trend = "Uptrend (HH/HL)"
    elif c < ema20 < ema50:
        trend = "Downtrend (LH/LL)"
    else:
        trend = "Sideways / Base"
    return trend, sup, res


# ==============================================================================
# TAB 1: NIFTY & BANKNIFTY (15m ANALYSIS + CANDLESTICK + ONCE-PER-15m TELEGRAM)
# ==============================================================================
def analyze_index_15m(fyers, label: str, symbol: str):
    df_1d = get_candles(fyers, symbol, "D", 45)
    df_15m = get_candles(fyers, symbol, "15", 7)
    if df_15m.empty or len(df_15m) < 22:
        return None

    now_ist = datetime.now(IST)
    last_ts = df_15m["datetime"].iloc[-1]
    if (now_ist - last_ts) < timedelta(minutes=15) and len(df_15m) >= 24:
        df_15m_closed = df_15m.iloc[:-1].reset_index(drop=True)
    else:
        df_15m_closed = df_15m.reset_index(drop=True)

    ind = compute_smf_mtf_indicator(df_15m_closed, ema_fast=20, ema_slow=50, vol_mult=1.3, lookback=20, df_1d_ref=df_1d)
    if ind.empty:
        return None
    last = ind.iloc[-1]
    pat_bias, pat_name = detect_candlestick_pattern(df_15m_closed)
    trend_txt, sup, res = compute_chart_structure(df_15m_closed)

    bull_rib = bool(last["bull_ribbon"])
    br = bool(last["br_signal"])
    bear_br = bool(last["bear_br"])
    ltp = round(float(last["close"]), 2)
    rsi = round(float(last["rsi"]), 1)
    bar_time = last["datetime"].strftime("%d-%b %H:%M")

    if br and pat_bias == "Bullish":
        signal = "🟢 Strong Bullish (BR + Candle)"
    elif bear_br and pat_bias == "Bearish":
        signal = "🔴 Strong Bearish (BD + Candle)"
    elif bull_rib and (pat_bias == "Bullish" or ltp > float(last["ema_fast"])):
        signal = "🟢 Bullish Bias"
    elif (not bull_rib) and (pat_bias == "Bearish" or ltp < float(last["ema_fast"])):
        signal = "🔴 Bearish Bias"
    else:
        signal = "🟡 Sideways / Wait"

    return {
        "Index": label,
        "Signal": signal,
        "Bar_Time_15m": bar_time,
        "Spot_LTP": ltp,
        "EMA_20": round(float(last["ema_fast"]), 2),
        "EMA_50": round(float(last["ema_slow"]), 2),
        "RSI_14": rsi,
        "Vol_x": round(float(last["vol_ratio"]), 2),
        "BR_Trigger": "BR 🚀" if br else ("BD 🔻" if bear_br else "-"),
        "Candle_Pattern": pat_name if pat_name else "None",
        "Chart_Trend": trend_txt,
        "Support_20b": sup,
        "Resistance_20b": res,
        "Prev_1D_Low_OB": round(float(last["prev_d_low"]), 2) if pd.notna(last["prev_d_low"]) else None,
        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(label.replace(' ', ''))}",
    }


def _index_15m_background_worker():
    while True:
        try:
            now_ist = datetime.now(IST)
            st_cfg = load_store()
            today_d = now_ist.strftime("%Y-%m-%d")
            token_ok = bool(st_cfg.get("access_token")) and (st_cfg.get("token_date") == today_d)
            in_market = (now_ist.weekday() < 5) and (dt_time(9, 15) <= now_ist.time() <= dt_time(15, 30))

            if st_cfg.get("bg_worker_enabled", True) and token_ok and in_market:
                fyers = fyersModel.FyersModel(
                    client_id=st_cfg["client_id"].strip(),
                    is_async=False,
                    token=st_cfg["access_token"].strip(),
                    log_path="",
                )
                state = load_alert_state()
                sent_set = set(state.get("sent_keys", []))
                slot = now_ist.strftime("%Y%m%d_%H") + f"_{now_ist.minute // 15}"

                for lbl, sym in [("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]:
                    info = analyze_index_15m(fyers, lbl, sym)
                    if not info:
                        continue
                    d_key = f"IDX15M|{lbl}|{slot}"
                    tg_msg = (
                        f"<b>📊 {lbl} — 15m Live Analysis</b>\n"
                        f"Signal: <b>{info['Signal']}</b>\n"
                        f"Spot: <b>{info['Spot_LTP']}</b> | Time: {info['Bar_Time_15m']}\n"
                        f"EMA20/50: {info['EMA_20']} / {info['EMA_50']} | RSI: {info['RSI_14']}\n"
                        f"Candle: <b>{info['Candle_Pattern']}</b> | BR: {info['BR_Trigger']}\n"
                        f"Trend: {info['Chart_Trend']} | S/R: {info['Support_20b']} / {info['Resistance_20b']}"
                    )
                    a_row = {
                        "time": now_ist.strftime("%I:%M:%S %p"),
                        "index": lbl,
                        "signal": info["Signal"],
                        "ltp": info["Spot_LTP"],
                        "candle": info["Candle_Pattern"],
                    }
                    dispatch_unique_notification(
                        d_key,
                        st_cfg.get("telegram_bot_token", ""),
                        st_cfg.get("telegram_chat_id", ""),
                        st_cfg.get("ntfy_topic", ""),
                        tg_msg,
                        f"{lbl} 15m: {info['Signal']}",
                        f"Spot {info['Spot_LTP']} | Candle: {info['Candle_Pattern']}",
                        a_row,
                        sent_set,
                        state,
                    )

                state["sent_keys"] = list(sent_set)
                state["last_bg_run"] = now_ist.strftime("%d-%b-%Y %I:%M:%S %p IST")
                save_alert_state(state)
        except Exception:
            pass

        now_sec = datetime.now(IST)
        sleep_secs = 900 - ((now_sec.minute % 15) * 60 + now_sec.second) + 10
        if sleep_secs < 20:
            sleep_secs += 900
        time.sleep(sleep_secs)


@st.cache_resource
def start_bg_worker_once():
    t = threading.Thread(target=_index_15m_background_worker, daemon=True)
    t.start()
    return True


# ==============================================================================
# TAB 2 WORKER: NIFTY 500 (EXCLUDING F&O) + HIGH DELIVERY/VOLUME + RSI>50
# + PRICE>VWAP + CONSOLIDATION BULLISH BREAKOUT + ANY BULLISH CANDLE
# ==============================================================================
def scan_single_non_fno_swing(
    item, ema_fast, ema_slow, vol_mult, lookback,
    min_rsi=50.0, require_vwap=True, require_consolidation=True,
    consol_lookback=8, max_consol_pct=2.2, min_deliv_pct=40.0,
    deliv_map=None, fyers_client=None,
):
    fyers_sym, s_name, sector = item
    if ema_fast >= ema_slow:
        ema_fast, ema_slow = ema_slow, ema_fast

    df_1d = fetch_yahoo_daily_df(s_name, range_str="6mo")
    if df_1d.empty or len(df_1d) < 40:
        return None

    df_intra = pd.DataFrame()
    if fyers_client is not None:
        df_intra = get_candles(fyers_client, fyers_sym, "15", 5)
    if df_intra.empty:
        df_intra = fetch_yahoo_df(s_name, range_str="5d", interval="15m")

    use_df = df_intra if (not df_intra.empty and len(df_intra) >= 15) else df_1d
    ind_intra = compute_smf_mtf_indicator(use_df, ema_fast=ema_fast, ema_slow=ema_slow, vol_mult=vol_mult, lookback=lookback)
    ind_daily = compute_smf_mtf_indicator(df_1d, ema_fast=ema_fast, ema_slow=ema_slow, vol_mult=vol_mult, lookback=lookback)
    if ind_intra.empty or ind_daily.empty:
        return None

    last_i = ind_intra.iloc[-1]
    last_d = ind_daily.iloc[-1]
    prev_d = ind_daily.iloc[-2]
    ltp = float(last_i["close"])
    prev_cl = float(prev_d["close"])
    if ltp <= 0 or prev_cl <= 0:
        return None

    rsi_val = float(last_i["rsi"])
    vwap_val = float(last_i["vwap"])
    vol_x = float(last_i["vol_ratio"])
    day_chg_pct = ((ltp - prev_cl) / prev_cl) * 100.0

    deliv_pct = deliv_map.get(s_name) if deliv_map else None
    daily_vol_sma = float(df_1d["volume"].rolling(20).mean().iloc[-2]) if len(df_1d) >= 22 else 1.0
    daily_accum_x = float(df_1d["volume"].iloc[-2]) / max(daily_vol_sma, 1.0)
    high_deliv_ok = (deliv_pct >= min_deliv_pct) if deliv_pct is not None else (daily_accum_x >= 1.15)

    rsi_ok = rsi_val > min_rsi
    vwap_ok = (ltp > vwap_val) if require_vwap else True

    is_breakout, box_range_pct = check_consolidation_bullish_breakout(
        use_df, lookback=int(consol_lookback), max_range_pct=float(max_consol_pct)
    )
    consol_ok = is_breakout if require_consolidation else (is_breakout or bool(last_i["br_signal"]))

    bull_candle = detect_bullish_candlestick_any(use_df)
    if not (rsi_ok and vwap_ok and high_deliv_ok and consol_ok and bull_candle):
        return None

    ema_f = float(last_d["ema_fast"])
    dist_ema20 = abs(float(last_d["low"]) - ema_f) / max(ema_f, 1.0)
    is_bottom_entry = (dist_ema20 <= 0.03) and (38.0 <= float(last_d["rsi"]) <= 65.0)

    if bool(last_d["bull_ribbon"]) and (is_bottom_entry or (45.0 <= float(last_d["rsi"]) <= 68.0)):
        trade_type = "📈 Swing (2–3 Weeks)"
    elif vol_x >= 1.8 and day_chg_pct >= 1.5:
        trade_type = "⚡ Intraday Momentum"
    else:
        trade_type = "📈 Swing + ⚡ Intraday"

    score = 55.0
    if is_breakout:
        score += 15.0
    if vol_x >= vol_mult:
        score += 10.0
    if deliv_pct is not None and deliv_pct >= 50.0:
        score += 10.0
    if rsi_val >= 55.0:
        score += 5.0
    if is_bottom_entry:
        score += 4.0
    score = round(min(99.0, score), 1)

    trend_txt, sup, res = compute_chart_structure(df_1d)
    sentiment = "🟢 Bullish Breakout" if is_breakout else "🟢 Bullish"

    # Sentiment first -> Stock name -> remaining details
    return {
        "Sentiment": sentiment,
        "Stock": s_name,
        "Sector": sector,
        "Trade_Type": trade_type,
        "Bottom_Entry": "✅ Yes" if is_bottom_entry else "—",
        "Score_%": score,
        "LTP": round(ltp, 2),
        "VWAP": round(vwap_val, 2),
        "RSI_14": round(rsi_val, 1),
        "Delivery_%": deliv_pct if deliv_pct is not None else "N/A",
        "Vol_x": round(vol_x, 2),
        "Box_Range_%": box_range_pct,
        "Day_Chg_%": round(day_chg_pct, 2),
        "Candle_Pattern": bull_candle,
        "Chart_Trend": trend_txt,
        "Support": sup,
        "Resistance": res,
        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
    }


def parse_delivery_csv_df(df_in: pd.DataFrame) -> dict:
    if df_in is None or df_in.empty:
        return {}
    df_c = df_in.copy()
    df_c.columns = [str(c).strip().upper() for c in df_c.columns]
    sym_col = next((c for c in ["SYMBOL", "TCKR_SYMB", "SECURITY", "TICKER", "NAME"] if c in df_c.columns), None)
    deliv_col = next(
        (c for c in ["DELIV_PER", "DELIV_PCT", "DELIVERY_PER", "DELIVERY %", "DELIV %", "% DELIVERABLE", "DELIVERY"] if c in df_c.columns),
        None,
    )
    if not sym_col:
        sym_col = df_c.columns[0]
    series_col = "SERIES" if "SERIES" in df_c.columns else None
    if series_col:
        eq_df = df_c[df_c[series_col].astype(str).str.strip() == "EQ"]
        if not eq_df.empty:
            df_c = eq_df
    out = {}
    for _, r in df_c.iterrows():
        raw_sym = str(r.get(sym_col, "")).strip().upper()
        raw_sym = raw_sym.replace("NSE:", "").replace("-EQ", "").replace(".NS", "").strip()
        if not raw_sym or raw_sym == "NAN":
            continue
        if deliv_col:
            try:
                val = float(str(r.get(deliv_col, "")).replace("%", "").strip())
                out[raw_sym] = round(val, 2)
            except Exception:
                out[raw_sym] = 50.0
        else:
            out[raw_sym] = 50.0
    return out


# ==============================================================================
# TAB 3 WORKER: POST-MARKET AUTO NSE CSV + ALL 5 CONDITIONS
# ==============================================================================
def scan_postmarket_nse_delivery_breakout(
    item, deliv_map, min_deliv_pct, min_rsi, require_vwap,
    require_consolidation, consol_lookback, max_consol_pct,
    vol_mult, ema_fast, ema_slow, fyers_client=None, is_uploaded_csv=False,
):
    fyers_sym, s_name, sector = item
    has_deliv_entry = bool(deliv_map) and (s_name in deliv_map)
    if deliv_map and not is_uploaded_csv and not has_deliv_entry:
        return None
    if has_deliv_entry:
        deliv_pct = float(deliv_map[s_name])
        if deliv_pct < min_deliv_pct:
            return None
    else:
        deliv_pct = None

    if ema_fast >= ema_slow:
        ema_fast, ema_slow = ema_slow, ema_fast

    df_1d = pd.DataFrame()
    if fyers_client is not None:
        df_1d = get_candles(fyers_client, fyers_sym, "D", 190)
    if df_1d.empty:
        df_1d = fetch_yahoo_daily_df(s_name, range_str="6mo")
    if df_1d.empty or len(df_1d) < 35:
        return None

    df_1d = df_1d.sort_values("datetime").drop_duplicates(subset=["datetime"]).reset_index(drop=True)
    ind = compute_smf_mtf_indicator(df_1d, ema_fast=ema_fast, ema_slow=ema_slow, vol_mult=vol_mult, lookback=20)
    if ind.empty:
        return None

    last = ind.iloc[-1]
    prev = ind.iloc[-2]
    ltp = float(last["close"])
    prev_cl = float(prev["close"])
    if ltp <= 0 or prev_cl <= 0:
        return None

    rsi_val = float(last["rsi"])
    vwap_val = float(last["vwap"])
    vol_x = float(last["vol_ratio"])
    day_chg_pct = ((ltp - prev_cl) / prev_cl) * 100.0

    rsi_ok = rsi_val > min_rsi
    # On 1D candles, session VWAP equals typical price (H+L+C)/3; require close >= EMA20 when VWAP filter is checked
    ema20_1d = float(last["ema_fast"])
    vwap_ok = (ltp >= ema20_1d * 0.995) if require_vwap else True
    is_breakout, box_range_pct = check_consolidation_bullish_breakout(
        df_1d, lookback=int(consol_lookback), max_range_pct=float(max_consol_pct)
    )
    consol_ok = is_breakout if require_consolidation else (is_breakout or bool(last["br_signal"]))
    bull_candle = detect_bullish_candlestick_any(df_1d)
    if not bull_candle and is_uploaded_csv and rsi_ok and vwap_ok:
        bull_candle = "Bullish Setup (CSV)"

    if not (rsi_ok and vwap_ok and consol_ok and bull_candle):
        return None

    score = 60.0 + min(20.0, (deliv_pct - min_deliv_pct) * 0.6) + (10.0 if is_breakout else 0.0) + (8.0 if vol_x >= vol_mult else 0.0)
    score = round(min(99.0, score), 1)
    trend_txt, sup, res = compute_chart_structure(df_1d)

    # Sentiment first -> Stock name -> remaining details
    return {
        "Sentiment": "🟢 Bullish (High Delivery Breakout)",
        "Stock": s_name,
        "Date": last["datetime"].strftime("%d-%b-%Y"),
        "Delivery_%": round(deliv_pct, 2),
        "RSI_14": round(rsi_val, 1),
        "LTP": round(ltp, 2),
        "VWAP": round(vwap_val, 2),
        "Day_Chg_%": round(day_chg_pct, 2),
        "Vol_x": round(vol_x, 2),
        "Box_Range_%": box_range_pct,
        "Candle_Pattern": bull_candle,
        "Score_%": score,
        "Sector": sector,
        "Chart_Trend": trend_txt,
        "Support": sup,
        "Resistance": res,
        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
    }


# ==============================================================================
# TAB 4: POST-MARKET IMPORTANT STOCK NEWS
# ==============================================================================
@st.cache_data(ttl=1200, show_spinner=False)
def fetch_stock_news(symbol_name: str, days_window: int = 2):
    try:
        query = urllib.parse.quote(f"{symbol_name} NSE stock news when:{days_window}d -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6)
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.content)
        out = []
        for item in root.findall(".//item")[:5]:
            title = item.find("title").text if item.find("title") is not None else ""
            link = item.find("link").text if item.find("link") is not None else ""
            pub = item.find("pubDate").text if item.find("pubDate") is not None else ""
            src_el = item.find("source")
            src = src_el.text.strip() if (src_el is not None and src_el.text) else ""
            if not title:
                continue
            low = f"{title} {src} {link}".lower()
            if any(b in low for b in BLOCKED_SOURCES):
                continue
            pub_str = pub
            if pub:
                try:
                    pub_str = parsedate_to_datetime(pub).astimezone(IST).strftime("%d-%b %I:%M %p")
                except Exception:
                    pass
            b_sc = sum(1 for w in BULLISH_WORDS if w in low)
            s_sc = sum(1 for w in BEARISH_WORDS if w in low)
            sent = "🟢 Bullish" if b_sc > s_sc else ("🔴 Bearish" if s_sc > b_sc else "⚪ Neutral")
            impact = 1
            cats = []
            for c_lbl, (kws, wt) in HIGH_IMPACT_KEYWORDS.items():
                if any(k in low for k in kws):
                    impact += wt
                    cats.append(c_lbl)
            out.append({
                "title": title,
                "source": src,
                "link": link,
                "published": pub_str,
                "sentiment": sent,
                "impact": impact,
                "catalyst": ", ".join(cats) if cats else "General Update",
            })
        return out
    except Exception:
        return []


# ==============================================================================
# LOGIN & NOTIFICATION SETTINGS (SAME FLOW AS EXISTING APP)
# ==============================================================================
store = load_store()
today_str = datetime.now(IST).strftime("%Y-%m-%d")
is_today_valid = bool(store["access_token"]) and (store["token_date"] == today_str)

if is_today_valid:
    st.success(f"✅ आजचा ({today_str}) Fyers Access Token सक्रिय आहे!")
else:
    st.warning("⚠️ आजचा Fyers Access Token तयार नाही. लॉगिन करून टोकन जनरेट करा (टॅब २/३/४ साठी Yahoo fallback मुळे स्कॅन चालू राहील).")

with st.expander("🔑 Fyers Daily Auto-Login & API Settings", expanded=not is_today_valid):
    client_id = st.text_input("Fyers App ID (Client ID)", value=store["client_id"], type="password")
    secret_key = st.text_input("Fyers Secret Key", value=store["secret_key"], type="password")
    redirect_uri = st.text_input("Redirect URI", value=store["redirect_uri"] or DEFAULT_REDIRECT_URI)

    if st.button("💾 API माहिती सेव्ह करा"):
        save_store(
            client_id, secret_key, redirect_uri, store["access_token"], store["token_date"],
            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""), store.get("ntfy_topic", ""),
            store.get("bg_worker_enabled", True),
        )
        st.success("API माहिती सेव्ह झाली!")
        st.rerun()

    if client_id.strip() and secret_key.strip():
        try:
            session = fyersModel.SessionModel(
                client_id=client_id.strip(),
                secret_key=secret_key.strip(),
                redirect_uri=redirect_uri.strip(),
                response_type="code",
                grant_type="authorization_code",
            )
            login_url = session.generate_authcode()
            st.markdown(f"### 👉 [पायरी १: येथे क्लिक करून Fyers मध्ये लॉगिन करा]({login_url})")
            redirect_or_code = st.text_input("पायरी २: Redirect URL किंवा auth_code पेस्ट करा")
            if st.button("⚡ Access Token Automatic मिळवा आणि सेव्ह करा"):
                if not redirect_or_code.strip():
                    st.error("कृपया Redirect URL किंवा auth_code पेस्ट करा.")
                else:
                    session.set_token(extract_auth_code(redirect_or_code))
                    res = session.generate_token()
                    new_token = res.get("access_token", "")
                    if new_token:
                        save_store(
                            client_id, secret_key, redirect_uri, new_token, today_str,
                            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""), store.get("ntfy_topic", ""),
                            store.get("bg_worker_enabled", True),
                        )
                        st.success("🎉 Access Token यशस्वीरित्या सेव्ह झाला!")
                        st.rerun()
                    else:
                        st.error(f"टोकन मिळाला नाही: {res}")
        except Exception as e:
            st.error(f"लॉगिन एरर: {e}")

with st.expander("📲 Telegram & Mobile Notification Settings", expanded=False):
    tg_token_in = st.text_input("Telegram Bot Token", value=store.get("telegram_bot_token", ""), type="password")
    tg_chat_in = st.text_input("Telegram Chat ID", value=store.get("telegram_chat_id", ""))
    ntfy_topic_in = st.text_input("Mobile Notification Topic (ntfy.sh)", value=store.get("ntfy_topic", ""))
    bg_worker_in = st.checkbox("🤖 दर 15 मिनिटांनी Nifty & BankNifty ऑटो-अलर्ट चालू ठेवा", value=bool(store.get("bg_worker_enabled", True)))
    c_n1, c_n2 = st.columns(2)
    with c_n1:
        if st.button("💾 Notification सेटिंग्ज सेव्ह करा"):
            save_store(
                store["client_id"], store["secret_key"], store["redirect_uri"],
                store["access_token"], store["token_date"],
                tg_token_in, tg_chat_in, ntfy_topic_in, bg_worker_in,
            )
            st.success("Notification सेटिंग्ज सेव्ह झाली!")
            st.rerun()
    with c_n2:
        if st.button("🔔 Test Notification पाठवा"):
            ok_tg, msg_tg = send_telegram_alert(tg_token_in, tg_chat_in, "🔔 <b>Bharat Market</b>: Telegram Alert Test यशस्वी!")
            ok_pu, msg_pu = send_mobile_push_alert(ntfy_topic_in, "Bharat Market Alert", "Test Notification यशस्वी!")
            st.info(f"Telegram: {'✅ ' + msg_tg if ok_tg else '⚠️ ' + msg_tg} | Push: {'✅ ' + msg_pu if ok_pu else '⚠️ ' + msg_pu}")

start_bg_worker_once()

# ==============================================================================
# GLOBAL MARKETS OVERVIEW (ALWAYS VISIBLE BEFORE TABS)
# ==============================================================================
st.markdown("### 🌍 Global Markets Performance (यादी)")
df_global = fetch_global_markets_performance()
if not df_global.empty:
    st.dataframe(df_global, use_container_width=True, hide_index=True)
else:
    st.info("Global market डेटा लोड होत आहे किंवा सध्या उपलब्ध नाही.")

fno_list = load_stock_universe("fno_stocks.csv")
n500_csv = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
n500_list = load_stock_universe(n500_csv)
fno_syms = {it[1] for it in fno_list}
n500_non_fno_list = [it for it in n500_list if it[1] not in fno_syms]

st.caption(
    f"Nifty 500: **{len(n500_list)}** | F&O: **{len(fno_list)}** | "
    f"Nifty 500 (F&O वगळून): **{len(n500_non_fno_list)}** | "
    f"Indicator: **SMF + MTF Order Block Approx (20, 50, 1.5, 20)**"
)

# ==============================================================================
# VERTICAL STACKED NAVIGATION (4 TABS)
# ==============================================================================
TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (15m Live + Candlestick + Auto Alert)",
    "2️⃣ Nifty 500 (F&O वगळून) — Delivery + RSI>50 + VWAP + Breakout",
    "3️⃣ Post-Market Auto NSE CSV — High Delivery Bullish Breakout",
    "4️⃣ Post-Market महत्वाच्या बातम्या (Next-Day Stock News)",
]

selected_tab = st.radio(
    "टॅब निवडा:",
    TAB_OPTIONS,
    index=0,
    label_visibility="collapsed",
    key="main_nav_v4",
)

# ==============================================================================
# TAB 1: NIFTY & BANKNIFTY (15m)
# ==============================================================================
if selected_tab == TAB_OPTIONS[0]:
    st.subheader("📈 टॅब १: Nifty 50 & BankNifty (दर १५ मिनिटांनी Live Analysis)")
    st.caption("प्रत्येक बंद झालेल्या १५-मिनिटांच्या कॅन्डलवर SMF Ribbon (20/50) + BR Breakout + Candlestick Pattern कन्फर्मेशन.")
    auto_15m = st.toggle("🔄 दर 15 मिनिटांनी ऑटो-अपडेट व Telegram अलर्ट (1x per 15m)", value=True)

    @st.fragment(run_every=900 if auto_15m else None)
    def render_tab1_indices():
        cur_st = load_store()
        if not cur_st.get("access_token") or cur_st.get("token_date") != today_str:
            st.warning("⚠️ Live 15m डेटासाठी वर जाऊन आजचा Fyers Access Token जनरेट करा.")
            return
        fyers = fyersModel.FyersModel(
            client_id=cur_st["client_id"].strip(),
            is_async=False,
            token=cur_st["access_token"].strip(),
            log_path="",
        )
        rows = []
        state = load_alert_state()
        sent_set = set(state.get("sent_keys", []))
        slot = datetime.now(IST).strftime("%Y%m%d_%H") + f"_{datetime.now(IST).minute // 15}"

        for lbl, sym in [("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]:
            info = analyze_index_15m(fyers, lbl, sym)
            if info:
                rows.append(info)
                d_key = f"IDX15M|{lbl}|{slot}"
                if d_key not in sent_set and auto_15m:
                    tg_msg = (
                        f"<b>📊 {lbl} — 15m Live Analysis</b>\n"
                        f"Signal: <b>{info['Signal']}</b> | Spot: <b>{info['Spot_LTP']}</b>\n"
                        f"Candle: <b>{info['Candle_Pattern']}</b> | BR: {info['BR_Trigger']}\n"
                        f"Trend: {info['Chart_Trend']} | S/R: {info['Support_20b']} / {info['Resistance_20b']}"
                    )
                    dispatch_unique_notification(
                        d_key, cur_st.get("telegram_bot_token", ""), cur_st.get("telegram_chat_id", ""),
                        cur_st.get("ntfy_topic", ""), tg_msg, f"{lbl} 15m: {info['Signal']}",
                        f"Spot {info['Spot_LTP']} | {info['Candle_Pattern']}",
                        {"time": datetime.now(IST).strftime("%I:%M:%S %p"), "index": lbl, "signal": info["Signal"], "ltp": info["Spot_LTP"]},
                        sent_set, state,
                    )
        state["sent_keys"] = list(sent_set)
        save_alert_state(state)

        if rows:
            st.dataframe(
                pd.DataFrame(rows),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
            st.caption(f"🕒 शेवटचे अपडेट: {datetime.now(IST).strftime('%d-%b-%Y %I:%M:%S %p IST')}")
        else:
            st.info("डेटा मिळाला नाही. मार्केट वेळ किंवा Fyers टोकन तपासा.")

    if st.button("⚡ आताच 15m चेक करा", use_container_width=True):
        st.rerun()
    render_tab1_indices()

# ==============================================================================
# TAB 2: NIFTY 500 (EXCLUDING F&O) + ALL 5 CONDITIONS
# ==============================================================================
elif selected_tab == TAB_OPTIONS[1]:
    st.subheader("💎 टॅब २: Nifty 500 (F&O वगळून) — Delivery + RSI>50 + VWAP + Breakout")
    st.caption("सर्व अटी: High Delivery/Volume, RSI > 50, Price > VWAP, Consolidation Bullish Breakout, आणि कोणताही Bullish Candlestick Pattern.")

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        t2_fast = st.number_input("Fast EMA", 5, 50, 20, key="t2_fast_v4")
    with c2:
        t2_slow = st.number_input("Slow EMA", 10, 200, 50, key="t2_slow_v4")
    with c3:
        t2_vol = st.slider("Volume Mult (x)", 1.0, 3.0, 1.5, 0.1, key="t2_vol_v4")
    with c4:
        t2_lb = st.number_input("BR Lookback", 5, 60, 20, key="t2_lb_v4")

    f1, f2, f3, f4 = st.columns(4)
    with f1:
        t2_rsi = st.slider("Min RSI", 40.0, 75.0, 50.0, 1.0, key="t2_rsi_v4")
    with f2:
        t2_deliv = st.slider("Min Delivery % (NSE)", 0.0, 80.0, 40.0, 5.0, key="t2_deliv_v4")
    with f3:
        t2_box_bars = st.number_input("Consolidation Bars", 4, 20, 8, key="t2_box_bars_v4")
    with f4:
        t2_box_pct = st.slider("Max Box Range %", 0.5, 5.0, 2.2, 0.1, key="t2_box_pct_v4")

    c_chk1, c_chk2, c_chk3 = st.columns(3)
    with c_chk1:
        t2_vwap_req = st.checkbox("Price > VWAP अनिवार्य", value=True, key="t2_vwap_v4")
    with c_chk2:
        t2_consol_req = st.checkbox("Consolidation Bullish Breakout अनिवार्य", value=True, key="t2_consol_v4")
    with c_chk3:
        t2_tg_alert = st.checkbox("📲 High Delivery Breakout चा Telegram अलर्ट पाठवा", value=True, key="t2_tg_v4")

    if st.button(f"🚀 संपूर्ण {len(n500_non_fno_list)} Non-F&O स्टॉक्स स्कॅन करा", type="primary", use_container_width=True):
        deliv_map, used_dt, _ = fetch_nse_delivery_csv(today_str)
        cur_st_t2 = load_store()
        fyers_t2 = None
        if cur_st_t2.get("access_token") and cur_st_t2.get("token_date") == today_str:
            fyers_t2 = fyersModel.FyersModel(
                client_id=cur_st_t2["client_id"].strip(),
                is_async=False,
                token=cur_st_t2["access_token"].strip(),
                log_path="",
            )

        hits = []
        p_bar = st.progress(0)
        st_lbl = st.empty()
        total = len(n500_non_fno_list)
        with ThreadPoolExecutor(max_workers=16) as ex:
            futs = [
                ex.submit(
                    scan_single_non_fno_swing,
                    it, int(t2_fast), int(t2_slow), float(t2_vol), int(t2_lb),
                    float(t2_rsi), bool(t2_vwap_req), bool(t2_consol_req),
                    int(t2_box_bars), float(t2_box_pct), float(t2_deliv),
                    deliv_map, fyers_t2,
                )
                for it in n500_non_fno_list
            ]
            done = 0
            for f in as_completed(futs):
                done += 1
                if done % 15 == 0 or done == total:
                    p_bar.progress(done / max(total, 1))
                    st_lbl.caption(f"⚡ स्कॅन सुरू: {done}/{total} स्टॉक्स तपासले...")
                res = f.result()
                if res:
                    hits.append(res)
        p_bar.empty()
        st_lbl.empty()
        hits.sort(key=lambda x: x["Score_%"], reverse=True)
        st.session_state["tab2_hits"] = hits
        st.session_state["tab2_deliv_dt"] = used_dt

        if t2_tg_alert and hits:
            state = load_alert_state()
            sent_set = set(state.get("sent_keys", []))
            tg_tok = cur_st_t2.get("telegram_bot_token", "")
            tg_cid = cur_st_t2.get("telegram_chat_id", "")
            ntfy_t = cur_st_t2.get("ntfy_topic", "")
            sent_cnt = 0
            for row in hits[:10]:
                dk = f"T2_DELIV|{row['Stock']}|{today_str}"
                msg = (
                    f"<b>💎 High Delivery Breakout — {row['Stock']}</b>\n"
                    f"Sentiment: <b>{row['Sentiment']}</b>\n"
                    f"Delivery %: <b>{row['Delivery_%']}</b> | Vol: {row['Vol_x']}x\n"
                    f"LTP: <b>{row['LTP']}</b> | VWAP: {row['VWAP']} | RSI: {row['RSI_14']}\n"
                    f"Candle: <b>{row['Candle_Pattern']}</b> | Score: {row['Score_%']}%"
                )
                ok = dispatch_unique_notification(
                    dk, tg_tok, tg_cid, ntfy_t, msg,
                    f"High Delivery: {row['Stock']}",
                    f"Deliv: {row['Delivery_%']}% | RSI: {row['RSI_14']} | {row['Candle_Pattern']}",
                    {"time": datetime.now(IST).strftime("%I:%M:%S %p"), "index": row["Stock"], "signal": row["Sentiment"], "ltp": row["LTP"]},
                    sent_set, state,
                )
                if ok:
                    sent_cnt += 1
            state["sent_keys"] = list(sent_set)
            save_alert_state(state)
            if sent_cnt > 0:
                st.toast(f"📲 {sent_cnt} High Delivery अलर्ट Telegram वर पाठवले!")

    if "tab2_hits" in st.session_state:
        t2_list = st.session_state["tab2_hits"]
        if st.session_state.get("tab2_deliv_dt"):
            st.caption(f"NSE Delivery Reference Date: **{st.session_state['tab2_deliv_dt']}**")
        if t2_list:
            st.success(f"🎯 {len(t2_list)} Bullish स्टॉक्स सापडले (Sentiment -> Stock -> Details):")
            st.dataframe(
                pd.DataFrame(t2_list),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्याच्या निकषानुसार कोणताही Bullish Non-F&O स्टॉक आढळला नाही.")

# ==============================================================================
# TAB 3: POST-MARKET AUTO NSE CSV + ALL 5 CONDITIONS
# ==============================================================================
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("📥 टॅब ३: Post-Market Auto NSE CSV — High Delivery Bullish Breakout")
    st.caption("मार्केट बंद झाल्यानंतर NSE Delivery CSV Auto-fetch करून सर्व ५ अटी (Delivery %, RSI > 50, Price > VWAP, Consolidation Breakout, Bullish Candle) पूर्ण करणाऱ्या स्टॉक्सची यादी.")

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        t3_date = st.date_input("NSE CSV तारीख", value=datetime.now(IST).date(), key="t3_date_v5")
    with c2:
        t3_deliv = st.slider("Min Delivery %", 10.0, 90.0, 45.0, 5.0, key="t3_deliv_v5")
    with c3:
        t3_rsi = st.slider("Min RSI (14)", 40.0, 75.0, 50.0, 1.0, key="t3_rsi_v5")
    with c4:
        t3_vol = st.slider("Volume Mult (x)", 1.0, 3.0, 1.4, 0.1, key="t3_vol_v5")

    b1, b2, b3, b4 = st.columns(4)
    with b1:
        t3_box_bars = st.number_input("Consolidation Bars", 4, 20, 8, key="t3_box_bars_v5")
    with b2:
        t3_box_pct = st.slider("Max Box Range %", 0.5, 6.0, 2.5, 0.1, key="t3_box_pct_v5")
    with b3:
        t3_vwap_req = st.checkbox("Price > VWAP", value=True, key="t3_vwap_v5")
    with b4:
        t3_consol_req = st.checkbox("Breakout अनिवार्य", value=True, key="t3_consol_v5")

    t3_tg_alert = st.checkbox("📲 Post-Market NSE High Delivery स्टॉक्सचा Telegram अलर्ट पाठवा", value=True, key="t3_tg_v5")
    uploaded_nse_csv = st.file_uploader("Uploaded CSV ला प्राधान्य दिले जाईल (NSE Bhavcopy / Delivery / Watchlist CSV)", type=["csv"])

    if st.button(f"📥 NSE CSV Auto-Fetch करून {len(n500_list)} स्टॉक्स स्कॅन करा", type="primary", use_container_width=True):
        deliv_map = {}
        used_date = ""
        src_note = ""

        is_uploaded_csv = False
        if uploaded_nse_csv is not None:
            try:
                df_up = pd.read_csv(uploaded_nse_csv)
                deliv_map = parse_delivery_csv_df(df_up)
                if deliv_map:
                    used_date = t3_date.strftime("%Y-%m-%d")
                    src_note = f"Uploaded CSV ({uploaded_nse_csv.name})"
                    is_uploaded_csv = True
                else:
                    st.warning("अपलोड केलेल्या CSV मधून स्टॉक चिन्हे वाचता आली नाहीत; NSE Auto-fetch वापरत आहे.")
            except Exception as e:
                st.error(f"CSV वाचण्यात अडचण: {e}")

        if not deliv_map:
            deliv_map, used_date, src_note = fetch_nse_delivery_csv(t3_date.strftime("%Y-%m-%d"))

        cur_st_t3 = load_store()
        fyers_t3 = None
        if cur_st_t3.get("access_token") and cur_st_t3.get("token_date") == today_str:
            fyers_t3 = fyersModel.FyersModel(
                client_id=cur_st_t3["client_id"].strip(),
                is_async=False,
                token=cur_st_t3["access_token"].strip(),
                log_path="",
            )

        hits = []
        p_bar = st.progress(0)
        st_lbl = st.empty()
        total = len(n500_list)
        with ThreadPoolExecutor(max_workers=14) as ex:
            futs = [
                ex.submit(
                    scan_postmarket_nse_delivery_breakout,
                    it, deliv_map, float(t3_deliv), float(t3_rsi),
                    bool(t3_vwap_req), bool(t3_consol_req),
                    int(t3_box_bars), float(t3_box_pct), float(t3_vol),
                    20, 50, fyers_t3, is_uploaded_csv,
                )
                for it in n500_list
            ]
            done = 0
            for f in as_completed(futs):
                done += 1
                if done % 15 == 0 or done == total:
                    p_bar.progress(done / max(total, 1))
                    st_lbl.caption(f"📥 तपासत आहे: {done}/{total} स्टॉक्स...")
                res = f.result()
                if res:
                    hits.append(res)
        p_bar.empty()
        st_lbl.empty()
        hits.sort(key=lambda x: (x["Delivery_%"] if isinstance(x["Delivery_%"], (int, float)) else -1.0, x["Score_%"]), reverse=True)
        st.session_state["tab3_hits"] = hits
        st.session_state["tab3_meta"] = {
            "source": src_note,
            "date": used_date or t3_date.strftime("%Y-%m-%d"),
            "csv_count": len(deliv_map),
            "matched": len(hits),
        }

        if t3_tg_alert and hits:
            state = load_alert_state()
            sent_set = set(state.get("sent_keys", []))
            tg_tok = cur_st_t3.get("telegram_bot_token", "")
            tg_cid = cur_st_t3.get("telegram_chat_id", "")
            ntfy_t = cur_st_t3.get("ntfy_topic", "")
            sent_cnt = 0
            for row in hits[:15]:
                dk = f"T3_NSE_DELIV|{row['Stock']}|{used_date or today_str}"
                msg = (
                    f"<b>📥 Post-Market High Delivery — {row['Stock']}</b>\n"
                    f"Sentiment: <b>{row['Sentiment']}</b>\n"
                    f"Delivery %: <b>{row['Delivery_%']}%</b> | Vol: {row['Vol_x']}x\n"
                    f"LTP: <b>{row['LTP']}</b> | VWAP: {row['VWAP']} | RSI: {row['RSI_14']}\n"
                    f"Candle: <b>{row['Candle_Pattern']}</b> | Date: {row['Date']}"
                )
                ok = dispatch_unique_notification(
                    dk, tg_tok, tg_cid, ntfy_t, msg,
                    f"NSE High Deliv: {row['Stock']}",
                    f"Deliv: {row['Delivery_%']}% | RSI: {row['RSI_14']} | {row['Candle_Pattern']}",
                    {"time": datetime.now(IST).strftime("%I:%M:%S %p"), "index": row["Stock"], "signal": row["Sentiment"], "ltp": row["LTP"]},
                    sent_set, state,
                )
                if ok:
                    sent_cnt += 1
            state["sent_keys"] = list(sent_set)
            save_alert_state(state)
            if sent_cnt > 0:
                st.toast(f"📲 {sent_cnt} Post-Market High Delivery अलर्ट Telegram वर पाठवले!")

    if "tab3_hits" in st.session_state:
        meta3 = st.session_state.get("tab3_meta", {})
        if meta3:
            st.caption(
                f"Source: **{meta3.get('source', '')}** | Date: **{meta3.get('date', '')}** | "
                f"CSV Stocks: **{meta3.get('csv_count', 0)}** | Matched: **{meta3.get('matched', 0)}**"
            )
        t3_list = st.session_state["tab3_hits"]
        if t3_list:
            st.success(f"✅ {len(t3_list)} स्टॉक्स सर्व अटी पूर्ण करत आहेत (Sentiment -> Stock -> Details):")
            st.dataframe(
                pd.DataFrame(t3_list),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info(
                f"निवडलेल्या निकषांनुसार कोणताही स्टॉक जुळला नाही. "
                f"सध्याचे फिल्टर: Min Delivery={t3_deliv}%, Min RSI={t3_rsi}, Price>VWAP={t3_vwap_req}, Breakout={t3_consol_req}. "
                f"RSI स्लायडर 40–45 वर करून किंवा Price>VWAP / Breakout तात्पुरते बंद करून पुन्हा तपासा."
            )

# ==============================================================================
# TAB 4: POST-MARKET IMPORTANT STOCK NEWS
# ==============================================================================
elif selected_tab == TAB_OPTIONS[3]:
    st.subheader("📰 टॅब ४: Post-Market महत्वाच्या बातम्या (पुढील दिवसावर परिणाम)")
    n_c1, n_c2 = st.columns([2, 1])
    with n_c1:
        n_limit = st.slider("किती Nifty 500 स्टॉक्सच्या बातम्या तपासायच्या?", 30, len(n500_list), min(100, len(n500_list)), 10)
    with n_c2:
        n_days = st.selectbox("कालावधी (दिवस)", [1, 2, 3], index=1)

    if st.button("📰 महत्वाच्या बातम्या स्कॅन करा", type="primary", use_container_width=True):
        news_hits = []
        pool = n500_list[:n_limit]
        p_bar = st.progress(0)
        st_lbl = st.empty()

        def _fetch_one(item):
            _, s_name, sector = item
            items = fetch_stock_news(s_name, days_window=int(n_days))
            if not items:
                return None
            top = sorted(items, key=lambda x: x["impact"], reverse=True)[0]
            if top["impact"] < 2:
                return None
            return {
                "Sentiment": top["sentiment"],
                "Stock": s_name,
                "Impact": top["impact"],
                "Sector": sector,
                "Catalyst": top["catalyst"],
                "Published": top["published"],
                "Headline": top["title"],
                "Source": top["source"],
                "Read": top["link"],
                "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
            }

        with ThreadPoolExecutor(max_workers=16) as ex:
            futs = [ex.submit(_fetch_one, it) for it in pool]
            done = 0
            for f in as_completed(futs):
                done += 1
                if done % 10 == 0 or done == len(pool):
                    p_bar.progress(done / max(len(pool), 1))
                    st_lbl.caption(f"📰 बातम्या तपासत आहे: {done}/{len(pool)}...")
                res = f.result()
                if res:
                    news_hits.append(res)
        p_bar.empty()
        st_lbl.empty()
        news_hits.sort(key=lambda x: x["Impact"], reverse=True)
        st.session_state["tab4_news"] = news_hits

    if "tab4_news" in st.session_state:
        n_list = st.session_state["tab4_news"]
        if n_list:
            st.success(f"🎯 {len(n_list)} महत्वाच्या बातम्या सापडल्या:")
            st.dataframe(
                pd.DataFrame(n_list),
                column_config={
                    "Read": st.column_config.LinkColumn("Article", display_text="Read News"),
                    "Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart"),
                },
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("निवडलेल्या कालावधीत कोणतीही हाय-इम्पॅक्ट बातमी आढळली नाही.")
