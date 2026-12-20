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

# ==============================================================================
# PAGE CONFIG & COMPACT MOBILE-FRIENDLY STYLING (NO DIMMING, VERTICAL TABS)
# ==============================================================================
st.set_page_config(page_title="भारत मार्केट", page_icon="📊", layout="wide")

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
    .stApp h1 { font-size: 1.32rem !important; line-height: 1.3 !important; margin-bottom: 0.3rem !important; }
    .stApp h2 { font-size: 1.10rem !important; line-height: 1.3 !important; margin-bottom: 0.25rem !important; }
    .stApp h3 { font-size: 0.98rem !important; line-height: 1.25 !important; margin-bottom: 0.2rem !important; }
    .stApp h4 { font-size: 0.90rem !important; line-height: 1.25 !important; margin-bottom: 0.15rem !important; }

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
        border-color: #00b09b;
        background-color: rgba(0, 176, 155, 0.08);
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown("<div style='font-size:1.25rem; font-weight:700; margin-bottom:0.2rem;'>📊 भारत मार्केट — SMF + MTF Order Block Screener</div>", unsafe_allow_html=True)

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
ALERT_STATE_FILE = "bg_alerts_state.json"
DEFAULT_REDIRECT_URI = "https://trade.fyers.in/api-login/redirect-uri/index.html"

GLOBAL_MARKETS_CONFIG = [
    ("Dow Jones", "^DJI", "US Index"),
    ("Nasdaq", "^IXIC", "US Tech"),
    ("GIFT / SGX Nifty", "^NSEI", "India Proxy"),
    ("Nikkei 225", "^N225", "Asia / Japan"),
    ("Gold", "GC=F", "Commodity"),
    ("Crude Oil (WTI)", "CL=F", "Energy"),
]

HIGH_IMPACT_KEYWORDS = {
    "Order Win / Contract": (["order", "wins", "won", "bagged", "contract", "mou", "partnership", "deal", "awarded"], 3),
    "Earnings / Results": (["q1", "q2", "q3", "q4", "profit", "revenue", "ebitda", "results", "earnings", "margin", "guidance"], 3),
    "Regulatory / USFDA / SEBI": (["usfda", "sebi", "rbi", "approval", "approved", "clearance", "penalty", "fine", "notice", "raid", "probe", "ban"], 4),
    "Corporate Action / M&A": (["dividend", "bonus", "buyback", "split", "acquisition", "acquire", "merger", "demerger", "stake buy", "qip"], 3),
    "Brokerage Rating": (["upgrade", "downgrade", "target raised", "target cut", "outperform", "buy rating", "sell rating"], 2),
    "Management / Governance": (["resign", "resignation", "ceo", "cfo", "md", "appointed", "fraud", "default"], 3),
}
BULLISH_WORDS = ["order", "wins", "won", "bagged", "profit", "surge", "jump", "approval", "approved", "usfda", "dividend", "bonus", "buyback", "upgrade", "target raised", "outperform", "buy rating", "contract", "expansion", "strong", "record", "growth", "rises", "gains", "clearance"]
BEARISH_WORDS = ["loss", "fall", "falls", "drop", "plunge", "penalty", "fine", "raid", "sebi", "notice", "downgrade", "cut", "sell rating", "fraud", "default", "resign", "probe", "investigation", "warning", "weak", "slump", "decline", "ban", "dispute"]
BLOCKED_SOURCES = ["upstox", "groww", "angelone", "5paisa", "zerodha", "icicidirect", "hdfcsec"]


# ==============================================================================
# LOGIN / TOKEN STORE & TELEGRAM / MOBILE NOTIFICATION (SAME AS BEFORE)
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


def save_store(client_id, secret_key, redirect_uri, access_token, token_date,
               telegram_bot_token="", telegram_chat_id="", ntfy_topic="", bg_worker_enabled=True):
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "client_id": str(client_id).strip(),
            "secret_key": str(secret_key).strip(),
            "redirect_uri": str(redirect_uri).strip(),
            "access_token": str(access_token).strip(),
            "token_date": token_date,
            "telegram_bot_token": str(telegram_bot_token).strip(),
            "telegram_chat_id": str(telegram_chat_id).strip(),
            "ntfy_topic": str(ntfy_topic).strip(),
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
            json={"chat_id": chat_id.strip(), "text": message, "parse_mode": "HTML", "disable_web_page_preview": True},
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
# GLOBAL MARKETS SNAPSHOT (ZERO FYERS QUOTA — SHOWN BEFORE TABS)
# ==============================================================================
@st.cache_data(ttl=180, show_spinner=False)
def fetch_global_markets_snapshot():
    """Fetches Dow Jones, Nasdaq, GIFT/SGX Nifty proxy, Nikkei 225, Gold, Crude Oil."""
    headers = {"User-Agent": "Mozilla/5.0"}
    rows = []
    for name, ticker, category in GLOBAL_MARKETS_CONFIG:
        price, chg, chg_pct = None, None, None
        status = "⚪ Flat"
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?interval=1d&range=5d"
            r = requests.get(url, headers=headers, timeout=6)
            if r.status_code == 200:
                res = r.json().get("chart", {}).get("result", [])
                if res:
                    meta = res[0].get("meta", {})
                    price = meta.get("regularMarketPrice")
                    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
                    if price is not None and prev not in (None, 0):
                        chg = float(price) - float(prev)
                        chg_pct = (chg / float(prev)) * 100.0
                        status = "🟢 Bullish" if chg_pct > 0.05 else ("🔴 Bearish" if chg_pct < -0.05 else "🟡 Flat")
        except Exception:
            pass

        rows.append({
            "Market": name,
            "Category": category,
            "Last Price": round(float(price), 2) if price is not None else "N/A",
            "Change": round(float(chg), 2) if chg is not None else "N/A",
            "Change %": round(float(chg_pct), 2) if chg_pct is not None else "N/A",
            "Trend": status,
        })
    return pd.DataFrame(rows)


# ==============================================================================
# STOCK UNIVERSE LOADER (NIFTY 500 EXCLUDING FnO)
# ==============================================================================
def load_stock_universe(csv_path: str) -> list:
    rows, seen, universe = [], set(), []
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
                rows.append((raw_sym, sector_val if sector_val and sector_val.lower() != "nan" else "Nifty 500"))
        except Exception:
            rows = []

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
# FAST DATA FETCHERS (FYERS + ZERO-QUOTA FALLBACK FOR FULL 500 SCAN)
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


def fetch_yahoo_daily_fallback(short_symbol, range_str="6mo"):
    """Fast zero-Fyers-quota daily OHLCV fallback so all 500 stocks scan reliably."""
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(short_symbol)}.NS?interval=1d&range={range_str}"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
        if r.status_code != 200:
            return pd.DataFrame()
        res = r.json().get("chart", {}).get("result", [])
        if not res:
            return pd.DataFrame()
        ts = res[0].get("timestamp", [])
        quote = (res[0].get("indicators", {}).get("quote", [{}]) or [{}])[0]
        if not ts:
            return pd.DataFrame()
        df = pd.DataFrame({
            "timestamp": ts,
            "open": quote.get("open", []),
            "high": quote.get("high", []),
            "low": quote.get("low", []),
            "close": quote.get("close", []),
            "volume": quote.get("volume", []),
        }).dropna(subset=["open", "high", "low", "close"])
        if df.empty:
            return pd.DataFrame()
        df["volume"] = df["volume"].fillna(0.0)
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
        return df.reset_index(drop=True)
    except Exception:
        return pd.DataFrame()


def get_closed_5m_df(df_5m):
    if df_5m is None or df_5m.empty or len(df_5m) < 3:
        return pd.DataFrame()
    now_ist = datetime.now(IST)
    if (now_ist - df_5m["datetime"].iloc[-1]) < timedelta(minutes=5):
        return df_5m.iloc[:-1].reset_index(drop=True)
    return df_5m.reset_index(drop=True)


# ==============================================================================
# SMF + MTF ORDER BLOCK & BR BREAKOUT INDICATOR ENGINE (PHOTO SCRIPT LOGIC)
# ==============================================================================
def compute_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    return (100 - (100 / (1 + rs))).fillna(50.0)


def compute_smf_mtf_indicator(
    df: pd.DataFrame,
    ema_fast: int = 20,
    ema_slow: int = 50,
    vol_mult: float = 1.5,
    lookback: int = 20,
) -> pd.DataFrame:
    """
    EXACT Python implementation of TradingView script shown in photo:
    SMF + MTF Order Block Approx (20, 50, 1.5, 20)
    - EMA Ribbon (ema_fast > ema_slow)
    - Previous Low (OB / Demand Reference)
    - Breakout (BR) + Volume Spike
    """
    if df is None or df.empty or len(df) < max(ema_slow, lookback) + 2:
        return pd.DataFrame()
    d = df.copy().sort_values("datetime").reset_index(drop=True)
    d["ema_fast"] = d["close"].ewm(span=ema_fast, adjust=False).mean()
    d["ema_slow"] = d["close"].ewm(span=ema_slow, adjust=False).mean()
    d["bull_ribbon"] = d["ema_fast"] > d["ema_slow"]
    d["prev_high"] = d["high"].shift(1).rolling(lookback).max()
    d["prev_low_ob"] = d["low"].shift(1).rolling(lookback).min()
    d["vol_sma20"] = d["volume"].rolling(20, min_periods=5).mean()
    d["vol_ratio"] = (d["volume"] / d["vol_sma20"].replace(0, float("nan"))).fillna(1.0)
    d["vol_spike"] = d["vol_ratio"] >= vol_mult
    d["rsi_14"] = compute_rsi(d["close"], 14)

    # Core BR signal matching the Pine Script
    d["br_signal"] = (d["close"] > d["prev_high"]) & d["bull_ribbon"] & d["vol_spike"]

    # Bottom-entry detection near Order Block / Demand Low or EMA Ribbon pullback
    d["near_ob_low"] = d["prev_low_ob"].notna() & (d["low"] <= d["prev_low_ob"] * 1.03) & (d["close"] > d["open"])
    d["near_ema_ribbon"] = (d["low"] <= d["ema_fast"] * 1.015) & (d["close"] >= d["ema_fast"] * 0.995) & d["bull_ribbon"]
    d["bottom_entry"] = (d["near_ob_low"] | d["near_ema_ribbon"]) & (d["rsi_14"].between(38, 62))
    return d


def analyze_technical_chart_1d(d_ind: pd.DataFrame) -> dict:
    """Performs full technical chart analysis on the enriched indicator DataFrame."""
    last = d_ind.iloc[-1]
    prev = d_ind.iloc[-2]
    cl = float(last["close"])
    op = float(last["open"])
    hi = float(last["high"])
    lo = float(last["low"])
    ema_f = float(last["ema_fast"])
    ema_s = float(last["ema_slow"])
    rsi = float(last["rsi_14"])
    vol_r = float(last["vol_ratio"])
    ob_low = float(last["prev_low_ob"]) if pd.notna(last["prev_low_ob"]) else lo
    res_high = float(last["prev_high"]) if pd.notna(last["prev_high"]) else hi

    # Candlestick Pattern
    rng = max(hi - lo, 1e-6)
    body = abs(cl - op)
    lw = min(op, cl) - lo
    uw = hi - max(op, cl)
    if (float(prev["close"]) < float(prev["open"])) and (cl > op) and (op <= float(prev["close"]) * 1.003) and (cl >= float(prev["open"]) * 0.997):
        candle_pat = "Bullish Engulfing"
    elif lw >= max(body * 1.8, rng * 0.45) and cl >= lo + rng * 0.55:
        candle_pat = "Hammer / Demand Wick"
    elif cl > op and (body / rng) >= 0.70:
        candle_pat = "Bullish Marubozu"
    elif uw >= max(body * 1.8, rng * 0.45) and cl <= hi - rng * 0.45:
        candle_pat = "Shooting Star"
    elif cl < op and (body / rng) >= 0.70:
        candle_pat = "Bearish Marubozu"
    else:
        candle_pat = "Bullish Candle" if cl > op else "Bearish Candle"

    # Support / Resistance / Target / SL
    support = round(min(ob_low, ema_s), 2)
    sl = round(max(lo, min(ema_f, ob_low)) * 0.985, 2)
    if sl >= cl:
        sl = round(cl * 0.95, 2)
    risk = max(cl - sl, cl * 0.02)
    t1 = round(cl + risk * 1.5, 2)
    t2 = round(cl + risk * 2.5, 2)

    trend = "🟢 Bullish Ribbon" if ema_f > ema_s else "🔴 Bearish Ribbon"
    return {
        "Trend": trend,
        "Candle_Pattern": candle_pat,
        "RSI": round(rsi, 1),
        "Vol_x": round(vol_r, 2),
        "Support_OB": round(support, 2),
        "Resistance": round(res_high, 2),
        "Stop_Loss": sl,
        "Target_1": t1,
        "Target_2": t2,
    }


# ==============================================================================
# TAB 1 HELPERS: NIFTY & BANKNIFTY 15-MIN OI + SMF TECHNICAL ANALYSIS
# ==============================================================================
def fetch_index_oi_sr(fyers, index_symbol, strike_count=12):
    try:
        res = fyers.optionchain(data={"symbol": index_symbol, "strikecount": strike_count, "timestamp": ""})
        if res.get("s") != "ok" or "data" not in res:
            return None, f"API Error: {res.get('message', res)}"
        options_chain = res["data"].get("optionsChain", [])
        if not options_chain:
            return None, "Option chain data उपलब्ध नाही."
        spot_ltp = None
        strikes = {}
        for row in options_chain:
            opt = str(row.get("option_type", "")).upper()
            k = row.get("strike_price")
            if opt == "" or k in (-1, 0, None):
                if row.get("ltp"):
                    spot_ltp = float(row["ltp"])
                continue
            k = float(k)
            strikes.setdefault(k, {"Strike": k, "CE_OI": 0, "CE_Chg_OI": 0, "PE_OI": 0, "PE_Chg_OI": 0})
            if opt == "CE":
                strikes[k]["CE_OI"] = int(row.get("oi", 0) or 0)
                strikes[k]["CE_Chg_OI"] = int(row.get("oich", 0) or 0)
            elif opt == "PE":
                strikes[k]["PE_OI"] = int(row.get("oi", 0) or 0)
                strikes[k]["PE_Chg_OI"] = int(row.get("oich", 0) or 0)
        df_oc = pd.DataFrame(sorted(strikes.values(), key=lambda x: x["Strike"]))
        if df_oc.empty:
            return None, "Strike data रिकामा आहे."
        spot_ltp = spot_ltp or float(df_oc["Strike"].median())
        ce_pos = df_oc[df_oc["CE_Chg_OI"] > 0]
        pe_pos = df_oc[df_oc["PE_Chg_OI"] > 0]
        res_row = ce_pos.loc[ce_pos["CE_Chg_OI"].idxmax()] if not ce_pos.empty else df_oc.loc[df_oc["CE_OI"].idxmax()]
        sup_row = pe_pos.loc[pe_pos["PE_Chg_OI"].idxmax()] if not pe_pos.empty else df_oc.loc[df_oc["PE_OI"].idxmax()]
        ce_sum = int(df_oc["CE_Chg_OI"].sum())
        pe_sum = int(df_oc["PE_Chg_OI"].sum())
        pcr = round(pe_sum / ce_sum, 2) if ce_sum != 0 else 0.0
        bias = "🟢 Bullish" if pe_sum > ce_sum * 1.15 else ("🔴 Bearish" if ce_sum > pe_sum * 1.15 else "🟡 Sideways")
        return {
            "spot": round(spot_ltp, 2),
            "res1": int(res_row["Strike"]),
            "res1_chg": int(res_row["CE_Chg_OI"]),
            "sup1": int(sup_row["Strike"]),
            "sup1_chg": int(sup_row["PE_Chg_OI"]),
            "ce_sum": ce_sum,
            "pe_sum": pe_sum,
            "pcr": pcr,
            "bias": bias,
            "df_oc": df_oc,
        }, None
    except Exception as e:
        return None, str(e)


def run_index_15m_cycle(fyers, tg_token, tg_chat_id, ntfy_topic, ema_fast=20, ema_slow=50, vol_mult=1.5, lookback=20, send_push=True):
    now_ist = datetime.now(IST)
    slot_key = now_ist.strftime("%Y-%m-%d_%H_") + f"{(now_ist.minute // 15) * 15:02d}"
    state = load_alert_state()
    sent_set = set(state.get("sent_keys", []))

    indices = [("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]
    results = []
    tg_lines = [f"<b>📊 15m Live Market Update ({now_ist.strftime('%d-%b %H:%M IST')})</b>"]

    for label, sym in indices:
        oi, err = fetch_index_oi_sr(fyers, sym)
        df_15 = get_candles(fyers, sym, "15", 10)
        ta_info = {}
        if not df_15.empty:
            d_ind = compute_smf_mtf_indicator(df_15, ema_fast, ema_slow, vol_mult, lookback)
            if not d_ind.empty:
                ta_info = analyze_technical_chart_1d(d_ind)
                ta_info["BR_Signal"] = "🚀 BR" if bool(d_ind["br_signal"].iloc[-1]) else "—"
        results.append({"label": label, "oi": oi, "err": err, "ta": ta_info})
        if oi:
            tg_lines.append(
                f"\n<b>{label}</b>: {oi['spot']} ({oi['bias']})\n"
                f"OI Sup: {oi['sup1']} | OI Res: {oi['res1']} | PCR: {oi['pcr']}\n"
                f"SMF: {ta_info.get('Trend', '-')} | {ta_info.get('Candle_Pattern', '-')} | RSI: {ta_info.get('RSI', '-')}"
            )

    if send_push and len(tg_lines) > 1:
        dedup_key = f"IDX15M|{slot_key}"
        full_msg = "\n".join(tg_lines)
        dispatch_unique_notification(
            dedup_key=dedup_key,
            tg_token=tg_token,
            tg_chat_id=tg_chat_id,
            ntfy_topic=ntfy_topic,
            tg_html=full_msg,
            push_title=f"15m Nifty/BankNifty Update ({now_ist.strftime('%H:%M')})",
            push_body="NIFTY & BANKNIFTY OI + SMF Technical Analysis तयार.",
            alert_row={"time": now_ist.strftime("%I:%M %p"), "type": "15m Index", "detail": "NIFTY & BANKNIFTY Live Update"},
            sent_set=sent_set,
            state=state,
        )
        state["sent_keys"] = list(sent_set)
        state["last_bg_run"] = now_ist.strftime("%d-%b %I:%M:%S %p IST")
        save_alert_state(state)

    return results


# ==============================================================================
# NEWS HELPER (TAB 4 — POST-MARKET IMPORTANT STOCK NEWS)
# ==============================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def fetch_stock_news(symbol_name, days_window=2):
    try:
        query = urllib.parse.quote(f"{symbol_name} stock news when:{days_window}d -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6)
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.content)
        now_ist = datetime.now(IST)
        cutoff = now_ist - timedelta(days=days_window)
        out = []
        for item in root.findall(".//item")[:8]:
            title = item.find("title").text if item.find("title") is not None else ""
            link = item.find("link").text if item.find("link") is not None else ""
            pub_raw = item.find("pubDate").text if item.find("pubDate") is not None else ""
            src_el = item.find("source")
            src = src_el.text.strip() if (src_el is not None and src_el.text) else ""
            if not title or any(b in f"{title} {src} {link}".lower() for b in BLOCKED_SOURCES):
                continue
            dt_obj = None
            pub_str = pub_raw
            if pub_raw:
                try:
                    dt_obj = parsedate_to_datetime(pub_raw).astimezone(IST)
                    if dt_obj < cutoff:
                        continue
                    pub_str = dt_obj.strftime("%d-%b %I:%M %p")
                except Exception:
                    pass
            low = title.lower()
            b_sc = sum(1 for w in BULLISH_WORDS if w in low)
            s_sc = sum(1 for w in BEARISH_WORDS if w in low)
            sent = "🟢 Bullish" if b_sc > s_sc else ("🔴 Bearish" if s_sc > b_sc else "⚪ Neutral")
            cat_score, cats = 1, []
            for cname, (kws, wt) in HIGH_IMPACT_KEYWORDS.items():
                if any(k in low for k in kws):
                    cats.append(cname)
                    cat_score += wt
            out.append({
                "title": title, "source": src, "link": link,
                "published": pub_str, "dt_obj": dt_obj,
                "sentiment": sent, "score": cat_score,
                "catalyst": ", ".join(cats) if cats else "General Update",
            })
        return out
    except Exception:
        return []


# ==============================================================================
# BACKGROUND 15-MIN WORKER FOR LIVE MARKET (NIFTY & BANKNIFTY ONCE PER 15m)
# ==============================================================================
def _bg_15m_worker():
    while True:
        try:
            now_ist = datetime.now(IST)
            cfg = load_store()
            today_d = now_ist.strftime("%Y-%m-%d")
            token_ok = bool(cfg.get("access_token")) and cfg.get("token_date") == today_d
            in_market = (now_ist.weekday() < 5) and (dt_time(9, 15) <= now_ist.time() <= dt_time(15, 30))
            if cfg.get("bg_worker_enabled", True) and token_ok and in_market:
                fyers_bg = fyersModel.FyersModel(client_id=cfg["client_id"].strip(), is_async=False, token=cfg["access_token"].strip(), log_path="")
                run_index_15m_cycle(
                    fyers_bg,
                    cfg.get("telegram_bot_token", ""),
                    cfg.get("telegram_chat_id", ""),
                    cfg.get("ntfy_topic", ""),
                    send_push=True,
                )
        except Exception:
            pass
        now_sec = datetime.now(IST)
        sleep_s = 900 - ((now_sec.minute % 15) * 60 + now_sec.second) + 5
        time.sleep(max(sleep_s, 30))


@st.cache_resource
def start_bg_worker():
    t = threading.Thread(target=_bg_15m_worker, daemon=True)
    t.start()
    return True


# ==============================================================================
# UI HEADER: FYERS LOGIN + TELEGRAM SETTINGS (SAME AS BEFORE)
# ==============================================================================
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
        save_store(client_id, secret_key, redirect_uri, store["access_token"], store["token_date"],
                   store["telegram_bot_token"], store["telegram_chat_id"], store["ntfy_topic"], store["bg_worker_enabled"])
        st.success("API माहिती सेव्ह झाली!")
        st.rerun()

    if client_id.strip() and secret_key.strip():
        try:
            session = fyersModel.SessionModel(
                client_id=client_id.strip(), secret_key=secret_key.strip(),
                redirect_uri=redirect_uri.strip(), response_type="code", grant_type="authorization_code"
            )
            login_url = session.generate_authcode()
            st.markdown(f"### 👉 [पायरी १: येथे क्लिक करून Fyers मध्ये लॉगिन करा]({login_url})")
            redirect_or_code = st.text_input("पायरी २: लॉगिननंतरची संपूर्ण Redirect URL (किंवा auth_code) येथे पेस्ट करा")
            if st.button("⚡ Access Token Automatic मिळवा आणि सेव्ह करा"):
                if not redirect_or_code.strip():
                    st.error("कृपया Redirect URL किंवा auth_code पेस्ट करा.")
                else:
                    session.set_token(extract_auth_code(redirect_or_code))
                    res = session.generate_token()
                    new_token = res.get("access_token", "")
                    if new_token:
                        save_store(client_id, secret_key, redirect_uri, new_token, today_str,
                                   store["telegram_bot_token"], store["telegram_chat_id"], store["ntfy_topic"], store["bg_worker_enabled"])
                        st.success("🎉 Access Token यशस्वीरित्या सेव्ह झाला!")
                        st.rerun()
                    else:
                        st.error(f"टोकन मिळाला नाही: {res}")
        except Exception as e:
            st.error(f"लॉगिन लिंक एरर: {e}")

with st.expander("📲 Telegram & Mobile Notification Settings", expanded=False):
    tg_token_in = st.text_input("Telegram Bot Token", value=store.get("telegram_bot_token", ""), type="password")
    tg_chat_in = st.text_input("Telegram Chat ID", value=store.get("telegram_chat_id", ""))
    ntfy_topic_in = st.text_input("Mobile Notification Topic (ntfy.sh)", value=store.get("ntfy_topic", ""))
    bg_on_in = st.checkbox("🤖 दर १५ मिनिटांनी Live Market (Nifty & BankNifty) ऑटो-नोटिफिकेशन चालू ठेवा", value=bool(store.get("bg_worker_enabled", True)))
    c_n1, c_n2 = st.columns(2)
    with c_n1:
        if st.button("💾 Notification सेटिंग्ज सेव्ह करा"):
            save_store(store["client_id"], store["secret_key"], store["redirect_uri"],
                       store["access_token"], store["token_date"], tg_token_in, tg_chat_in, ntfy_topic_in, bg_on_in)
            st.success("सेव्ह झाले!")
            st.rerun()
    with c_n2:
        if st.button("🔔 Test Notification पाठवा"):
            ok_tg, m_tg = send_telegram_alert(tg_token_in, tg_chat_in, "🔔 <b>Bharat Market</b>: Telegram Alert Test यशस्वी!")
            ok_pu, m_pu = send_mobile_push_alert(ntfy_topic_in, "Bharat Market", "मोबाईल नोटिफिकेशन टेस्ट यशस्वी!")
            st.info(f"Telegram: {'✅' if ok_tg else '⚠️'} {m_tg} | Push: {'✅' if ok_pu else '⚠️'} {m_pu}")

start_bg_worker()

# ==============================================================================
# GLOBAL MARKETS OVERVIEW (SHOWN BEFORE TABS AS A LIST/TABLE)
# ==============================================================================
st.markdown("### 🌍 ग्लोबल मार्केट परफॉर्मन्स (टॅब उघडण्यापूर्वी)")
df_global = fetch_global_markets_snapshot()
st.dataframe(df_global, use_container_width=True, hide_index=True)

# Load universes: Nifty 500 EXCLUDING FnO
fno_list = load_stock_universe("fno_stocks.csv")
n500_csv = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
n500_list = load_stock_universe(n500_csv)
fno_symbols_set = {x[1] for x in fno_list}
n500_ex_fno_list = [x for x in n500_list if x[1] not in fno_symbols_set]
st.caption(f"Nifty 500: **{len(n500_list)}** | FnO वगळलेले (Cash Nifty 500): **{len(n500_ex_fno_list)}** | शेवटचा 15m अपडेट: **{load_alert_state().get('last_bg_run') or 'प्रतीक्षेत'}**")

# Common SMF + MTF Indicator Parameters (matching photo script)
with st.expander("⚙️ SMF + MTF Order Block Indicator Parameters (20, 50, 1.5, 20)", expanded=False):
    ip1, ip2, ip3, ip4 = st.columns(4)
    with ip1:
        SMF_FAST = st.number_input("Fast EMA", 5, 50, 20, 1)
    with ip2:
        SMF_SLOW = st.number_input("Slow EMA", 10, 200, 50, 1)
    with ip3:
        SMF_VOL_MULT = st.number_input("Volume Spike (x)", 1.0, 4.0, 1.5, 0.1)
    with ip4:
        SMF_LOOKBACK = st.number_input("Breakout Lookback", 5, 60, 20, 1)

# ==============================================================================
# VERTICAL TABS (4 TABS AS REQUESTED)
# ==============================================================================
TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (दर 15 मिनिट Live Analysis + Notification)",
    "2️⃣ Nifty 500 (FnO वगळून) — 2-3 आठवडे Bullish Swing + Bottom Entry",
    "3️⃣ आज 2%–10% Bullish Nifty 500 → उद्या Continue Bullish?",
    "4️⃣ मार्केट बंद झाल्यानंतरच्या महत्त्वाच्या बातम्या (Post-Market News)",
]
selected_tab = st.radio("विभाग निवडा:", TAB_OPTIONS, index=0, label_visibility="collapsed", key="nav_main")


# ==============================================================================
# TAB 1: NIFTY & BANKNIFTY (15-MIN LIVE ANALYSIS + SINGLE NOTIFICATION PER 15M)
# ==============================================================================
if selected_tab == TAB_OPTIONS[0]:
    st.subheader("📈 टॅब १: Nifty 50 & BankNifty — दर 15 मिनिटांनी Live Analysis")
    c_i1, c_i2, c_i3 = st.columns([2, 1, 1])
    with c_i1:
        auto_15m = st.toggle("🔄 दर १५ मिनिटांनी Live Market स्कॅन चालू ठेवा", value=True)
    with c_i2:
        send_idx_tg = st.checkbox("📲 दर 15m नंतर एकदाच Telegram पाठवा", value=True)
    with c_i3:
        btn_idx_now = st.button("⚡ आताच तपासा", use_container_width=True)

    @st.fragment(run_every=900 if auto_15m else None)
    def render_tab1():
        cfg = load_store()
        if not cfg.get("access_token") or not cfg.get("client_id"):
            st.warning("कृपया वर जाऊन Fyers Access Token जनरेट करा.")
            return
        fyers_i = fyersModel.FyersModel(client_id=cfg["client_id"].strip(), is_async=False, token=cfg["access_token"].strip(), log_path="")
        res_list = run_index_15m_cycle(
            fyers_i, cfg.get("telegram_bot_token", ""), cfg.get("telegram_chat_id", ""), cfg.get("ntfy_topic", ""),
            ema_fast=int(SMF_FAST), ema_slow=int(SMF_SLOW), vol_mult=float(SMF_VOL_MULT), lookback=int(SMF_LOOKBACK),
            send_push=bool(send_idx_tg),
        )
        cols = st.columns(2)
        for col, item in zip(cols, res_list):
            with col:
                st.markdown(f"### {item['label']}")
                oi = item["oi"]
                if oi:
                    st.metric("Spot LTP", f"{oi['spot']:,.2f}", oi["bias"])
                    st.success(f"🟢 OI Support: **{oi['sup1']:,}** (PE Chg: {oi['sup1_chg']:+,})")
                    st.error(f"🔴 OI Resistance: **{oi['res1']:,}** (CE Chg: {oi['res1_chg']:+,})")
                    st.caption(f"Chg OI PCR: **{oi['pcr']}**")
                else:
                    st.error(item["err"] or "OI डेटा उपलब्ध नाही.")
                ta = item["ta"]
                if ta:
                    st.markdown(
                        f"**Technical Chart (SMF 15m):** {ta.get('Trend')} | **{ta.get('Candle_Pattern')}** | "
                        f"Signal: **{ta.get('BR_Signal')}**  \n"
                        f"RSI: **{ta.get('RSI')}** | Vol: **{ta.get('Vol_x')}x** | "
                        f"OB Sup: **{ta.get('Support_OB')}** | Res: **{ta.get('Resistance')}** | SL: **{ta.get('Stop_Loss')}** | T1: **{ta.get('Target_1')}**"
                    )
    render_tab1()


# ==============================================================================
# TAB 2: NIFTY 500 (EXCLUDING FnO) — 2-3 WEEK BULLISH SWING + BOTTOM ENTRY
# ==============================================================================
elif selected_tab == TAB_OPTIONS[1]:
    st.subheader("🚀 टॅब २: Nifty 500 (FnO वगळून) — 2–3 आठवड्यात फक्त Bullish होणारे स्टॉक्स")
    st.caption(
        "एकाच यादीत प्रत्येक स्टॉकसाठी **Swing / Intraday योग्य प्रकार**, **Bottom Entry डिटेक्शन**, "
        "आणि **SMF + MTF Order Block Technical Chart ॲनालिसिस** दाखवले आहे."
    )

    if st.button("🚀 सर्व Nifty 500 (FnO वगळून) फास्ट स्कॅन करा", type="primary", use_container_width=True, key="btn_t2_scan"):
        cfg = load_store()
        tok, cid = cfg.get("access_token", "").strip(), cfg.get("client_id", "").strip()
        p_bar = st.progress(0)
        status_txt = st.empty()
        rows_t2 = []

        def _scan_t2_stock(item):
            f_sym, s_name, sec = item
            df_d = fetch_yahoo_daily_fallback(s_name, range_str="6mo")
            if df_d.empty and tok and cid:
                fyers_t = fyersModel.FyersModel(client_id=cid, is_async=False, token=tok, log_path="")
                df_d = get_candles(fyers_t, f_sym, "D", 160)
            if df_d.empty:
                return None
            d_ind = compute_smf_mtf_indicator(df_d, int(SMF_FAST), int(SMF_SLOW), float(SMF_VOL_MULT), int(SMF_LOOKBACK))
            if d_ind.empty:
                return None
            last = d_ind.iloc[-1]
            # Only Bullish candidates (Ribbon Bullish OR Bottom Entry recovery)
            if not (bool(last["bull_ribbon"]) or bool(last["bottom_entry"])):
                return None
            if float(last["close"]) <= float(last["ema_slow"]) * 0.97:
                return None
            ta = analyze_technical_chart_1d(d_ind)
            is_bottom = bool(last["bottom_entry"])
            is_br = bool(last["br_signal"])
            trade_type = "📈 Swing (2–3W)" if (bool(last["bull_ribbon"]) and not is_br) else ("⚡ Intraday + Swing" if is_br else "📈 Swing (Bottom)")
            entry_tag = "🟢 Bottom Entry" if is_bottom else ("🚀 BR Breakout" if is_br else "🟡 Trend Pullback")
            score = (35 if is_bottom else 0) + (30 if is_br else 0) + (20 if bool(last["bull_ribbon"]) else 0) + (15 if float(last["vol_ratio"]) >= 1.2 else 0)
            if score < 35:
                return None
            return {
                "Score": score,
                "Stock": s_name,
                "Sector": sec,
                "Trade_Type": trade_type,
                "Entry_Signal": entry_tag,
                "LTP": round(float(last["close"]), 2),
                "Candle_Pattern": ta["Candle_Pattern"],
                "Trend": ta["Trend"],
                "RSI": ta["RSI"],
                "Vol_x": ta["Vol_x"],
                "OB_Support": ta["Support_OB"],
                "Stop_Loss": ta["Stop_Loss"],
                "Target_1": ta["Target_1"],
                "Target_2": ta["Target_2"],
                "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
            }

        total_u = len(n500_ex_fno_list)
        with ThreadPoolExecutor(max_workers=20) as ex:
            futs = [ex.submit(_scan_t2_stock, it) for it in n500_ex_fno_list]
            for i, f in enumerate(as_completed(futs), 1):
                if i % 15 == 0 or i == total_u:
                    p_bar.progress(i / max(total_u, 1))
                    status_txt.caption(f"⚡ स्कॅन सुरू: {i}/{total_u} Nifty 500 (Non-FnO) स्टॉक्स...")
                res = f.result()
                if res:
                    rows_t2.append(res)
        p_bar.empty()
        status_txt.empty()
        rows_t2.sort(key=lambda x: (x["Score"], x["Vol_x"]), reverse=True)
        st.session_state["tab2_results"] = rows_t2

    if "tab2_results" in st.session_state:
        r2 = st.session_state["tab2_results"]
        if r2:
            st.success(f"🎯 {len(r2)} फक्त Bullish (Swing / Bottom Entry / Intraday) स्टॉक्स सापडले!")
            st.dataframe(
                pd.DataFrame(r2),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्याच्या निकषांनुसार कोणताही स्टॉक आढळला नाही.")


# ==============================================================================
# TAB 3: TODAY 2%–10% BULLISH NIFTY 500 -> TOMORROW CONTINUE BULLISH?
# ==============================================================================
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("🔥 टॅब ३: आज 2% ते 10% Bullish झालेले Nifty 500 → उद्या Continue Bullish?")
    st.caption("सर्व Nifty 500 स्टॉक्समधून आज +2% ते +10% वाढलेले स्टॉक्स शोधून SMF Ribbon + Volume + Close Strength वरून उद्याचा अंदाज देतो.")

    if st.button("🔎 आजचे 2%–10% Bullish Nifty 500 तपासा (उद्याचा अंदाज)", type="primary", use_container_width=True, key="btn_t3_scan"):
        p_bar = st.progress(0)
        status_txt = st.empty()
        rows_t3 = []

        def _scan_t3_stock(item):
            _, s_name, sec = item
            df_d = fetch_yahoo_daily_fallback(s_name, range_str="6mo")
            if df_d.empty or len(df_d) < 55:
                return None
            prev_c = float(df_d["close"].iloc[-2])
            cur_c = float(df_d["close"].iloc[-1])
            if prev_c <= 0:
                return None
            chg_pct = ((cur_c - prev_c) / prev_c) * 100.0
            if not (2.0 <= chg_pct <= 10.0):
                return None
            d_ind = compute_smf_mtf_indicator(df_d, int(SMF_FAST), int(SMF_SLOW), float(SMF_VOL_MULT), int(SMF_LOOKBACK))
            if d_ind.empty:
                return None
            ta = analyze_technical_chart_1d(d_ind)
            last = d_ind.iloc[-1]
            hi, lo = float(last["high"]), float(last["low"])
            close_pos = (cur_c - lo) / max(hi - lo, 1e-6)
            cont_score = (
                (30 if bool(last["bull_ribbon"]) else 0)
                + (25 if float(last["vol_ratio"]) >= 1.3 else 10)
                + (25 if close_pos >= 0.70 else 0)
                + (20 if 48 <= ta["RSI"] <= 72 else 0)
            )
            verdict = "🟢 High Chance Continue" if cont_score >= 75 else ("🟡 Watch / Moderate" if cont_score >= 50 else "🔴 Weak / Profit Booking Risk")
            return {
                "Tomorrow_Outlook": verdict,
                "Continue_Score_%": cont_score,
                "Stock": s_name,
                "Sector": sec,
                "Today_Chg_%": round(chg_pct, 2),
                "LTP": round(cur_c, 2),
                "Close_Strength_%": round(close_pos * 100, 1),
                "Trend": ta["Trend"],
                "Candle_Pattern": ta["Candle_Pattern"],
                "RSI": ta["RSI"],
                "Vol_x": ta["Vol_x"],
                "Resistance": ta["Resistance"],
                "Stop_Loss": ta["Stop_Loss"],
                "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
            }

        total_u = len(n500_list)
        with ThreadPoolExecutor(max_workers=20) as ex:
            futs = [ex.submit(_scan_t3_stock, it) for it in n500_list]
            for i, f in enumerate(as_completed(futs), 1):
                if i % 15 == 0 or i == total_u:
                    p_bar.progress(i / max(total_u, 1))
                    status_txt.caption(f"🔥 स्कॅन सुरू: {i}/{total_u} Nifty 500 स्टॉक्स...")
                res = f.result()
                if res:
                    rows_t3.append(res)
        p_bar.empty()
        status_txt.empty()
        rows_t3.sort(key=lambda x: (x["Continue_Score_%"], x["Today_Chg_%"]), reverse=True)
        st.session_state["tab3_results"] = rows_t3

    if "tab3_results" in st.session_state:
        r3 = st.session_state["tab3_results"]
        if r3:
            st.success(f"✅ आज +2% ते +10% वाढलेले {len(r3)} Nifty 500 स्टॉक्स तपासले!")
            st.dataframe(
                pd.DataFrame(r3),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("आज 2% ते 10% दरम्यान वाढलेले स्टॉक्स आढळले नाहीत.")


# ==============================================================================
# TAB 4: POST-MARKET IMPORTANT STOCK NEWS (ENGLISH + TECHNICAL SUMMARY)
# ==============================================================================
elif selected_tab == TAB_OPTIONS[3]:
    st.subheader("📰 टॅब ४: मार्केट बंद झाल्यानंतरच्या महत्त्वाच्या स्टॉक बातम्या (Post-Market News)")
    st.caption("प्रत्येक दिवसाच्या मार्केट क्लोजिंगनंतर (3:30 PM IST नंतर) आलेल्या महत्त्वाच्या बातम्या आणि त्या स्टॉकचा Technical Trend.")

    news_cap = st.slider("किती Nifty 500 स्टॉक्सच्या बातम्या तपासायच्या?", 25, len(n500_list), min(100, len(n500_list)), 25)
    if st.button("📰 Post-Market News व Technical Trend स्कॅन करा", type="primary", use_container_width=True, key="btn_t4_scan"):
        p_bar = st.progress(0)
        status_txt = st.empty()
        rows_t4 = []

        def _scan_t4(item):
            _, s_name, sec = item
            items = fetch_stock_news(s_name, days_window=2)
            if not items:
                return None
            # Prefer news published after 3:30 PM IST or highest impact recent news
            best = sorted(items, key=lambda x: (1 if (x["dt_obj"] and x["dt_obj"].time() >= dt_time(15, 30)) else 0, x["score"]), reverse=True)[0]
            after_close = "🌙 After 3:30 PM" if (best["dt_obj"] and best["dt_obj"].time() >= dt_time(15, 30)) else "☀️ Intraday/Recent"
            df_d = fetch_yahoo_daily_fallback(s_name, range_str="3mo")
            trend_str = "-"
            if not df_d.empty:
                d_ind = compute_smf_mtf_indicator(df_d, int(SMF_FAST), int(SMF_SLOW), float(SMF_VOL_MULT), int(SMF_LOOKBACK))
                if not d_ind.empty:
                    trend_str = "🟢 Bullish" if bool(d_ind["bull_ribbon"].iloc[-1]) else "🔴 Bearish"
            return {
                "Timing": after_close,
                "Impact_Score": best["score"],
                "Sentiment": best["sentiment"],
                "Stock": s_name,
                "Sector": sec,
                "Tech_Trend": trend_str,
                "Catalyst": best["catalyst"],
                "Published": best["published"],
                "Headline": best["title"],
                "Article": best["link"],
                "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
            }

        target = n500_list[:news_cap]
        with ThreadPoolExecutor(max_workers=16) as ex:
            futs = [ex.submit(_scan_t4, it) for it in target]
            for i, f in enumerate(as_completed(futs), 1):
                if i % 10 == 0 or i == len(target):
                    p_bar.progress(i / max(len(target), 1))
                    status_txt.caption(f"📰 बातम्या तपासत आहे: {i}/{len(target)}...")
                res = f.result()
                if res:
                    rows_t4.append(res)
        p_bar.empty()
        status_txt.empty()
        rows_t4.sort(key=lambda x: (1 if "After" in x["Timing"] else 0, x["Impact_Score"]), reverse=True)
        st.session_state["tab4_results"] = rows_t4

    if "tab4_results" in st.session_state:
        r4 = st.session_state["tab4_results"]
        if r4:
            st.success(f"🎯 {len(r4)} स्टॉक्ससाठी महत्त्वाच्या बातम्या सापडल्या!")
            st.dataframe(
                pd.DataFrame(r4),
                column_config={
                    "Article": st.column_config.LinkColumn("Article", display_text="Read EN"),
                    "Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart"),
                },
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्या नवीन Post-Market बातमी आढळली नाही.")
