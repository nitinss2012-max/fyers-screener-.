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

# Mobile-friendly compact CSS + Vertical Stacked Navigation + Zero Dimming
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

    .stApp h1 { font-size: 1.3rem !important; line-height: 1.25 !important; margin-bottom: 0.25rem !important; }
    .stApp h2 { font-size: 1.1rem !important; line-height: 1.25 !important; margin-bottom: 0.25rem !important; }
    .stApp h3 { font-size: 0.98rem !important; line-height: 1.25 !important; margin-bottom: 0.2rem !important; }
    .stApp h4 { font-size: 0.9rem !important; line-height: 1.2 !important; margin-bottom: 0.2rem !important; }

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
    "<div style='font-size:1.25rem; font-weight:700; margin-bottom:0.2rem;'>📊 भारत मार्केट — SMF + MTF Edition</div>",
    unsafe_allow_html=True,
)

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
ALERT_STATE_FILE = "bg_alerts_state.json"
DEFAULT_REDIRECT_URI = "https://trade.fyers.in/api-login/redirect-uri/index.html"

GLOBAL_INDICES = [
    ("🇺🇸 S&P 500", "^GSPC"),
    ("🇺🇸 Nasdaq", "^IXIC"),
    ("🇺🇸 Dow Jones", "^DJI"),
    ("🇯🇵 Nikkei 225", "^N225"),
    ("🇭🇰 Hang Seng", "^HSI"),
    ("🇩🇪 DAX", "^GDAXI"),
    ("🇬🇧 FTSE 100", "^FTSE"),
    ("🛢️ Brent Crude", "BZ=F"),
    ("🥇 Gold", "GC=F"),
]

HIGH_IMPACT_KEYWORDS = {
    "order win / contract": (["order", "wins", "won", "bagged", "contract", "mou", "partnership", "deal", "awarded"], 3),
    "earnings / results": (["q1", "q2", "q3", "q4", "profit", "revenue", "ebitda", "results", "earnings", "margin", "guidance"], 3),
    "regulatory / usfda / sebi": (["usfda", "sebi", "rbi", "approval", "approved", "clearance", "penalty", "fine", "notice", "raid", "probe", "ban", "show cause"], 4),
    "corporate action / m&a": (["dividend", "bonus", "buyback", "split", "acquisition", "acquire", "merger", "demerger", "stake buy", "fund raise", "qip"], 3),
    "brokerage rating / target": (["upgrade", "downgrade", "target raised", "target cut", "outperform", "buy rating", "sell rating", "overweight", "underweight"], 2),
    "management / governance": (["resign", "resignation", "ceo", "cfo", "md", "appointed", "fraud", "default", "fire"], 3),
}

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


# ==============================================================================
# STORE, AUTH & TELEGRAM / MOBILE NOTIFICATION HELPERS (UNCHANGED FLOW)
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
                for k in data:
                    if k in saved and saved[k] not in ("", None):
                        data[k] = saved[k]
        except Exception:
            pass
    return data


def save_store(
    client_id,
    secret_key,
    redirect_uri,
    access_token,
    token_date,
    telegram_bot_token="",
    telegram_chat_id="",
    ntfy_topic="",
    bg_worker_enabled=True,
):
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump(
            {
                "client_id": str(client_id).strip(),
                "secret_key": str(secret_key).strip(),
                "redirect_uri": str(redirect_uri).strip(),
                "access_token": str(access_token).strip(),
                "token_date": token_date,
                "telegram_bot_token": str(telegram_bot_token).strip(),
                "telegram_chat_id": str(telegram_chat_id).strip(),
                "ntfy_topic": str(ntfy_topic).strip(),
                "bg_worker_enabled": bool(bg_worker_enabled),
            },
            f,
        )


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
        url = f"https://ntfy.sh/{clean_topic}"
        resp = requests.post(
            url,
            data=message.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Priority": "high",
                "Tags": "chart_with_upwards_trend",
            },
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


# ==============================================================================
# STOCK UNIVERSE (NIFTY 500 EXCLUDING F&O)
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
            ("APARINDS", "Capital Goods"),
            ("KPITTECH", "IT"),
            ("SUZLON", "Energy"),
            ("CAMS", "Financial Services"),
            ("MAZDA", "Capital Goods"),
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
# GLOBAL MARKETS SNAPSHOT (SHOWN ABOVE TABS)
# ==============================================================================
@st.cache_data(ttl=300, show_spinner=False)
def fetch_global_market_performance():
    results = []
    headers = {"User-Agent": "Mozilla/5.0"}
    for label, ticker in GLOBAL_INDICES:
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?range=5d&interval=1d"
            r = requests.get(url, headers=headers, timeout=5)
            if r.status_code != 200:
                continue
            js = r.json()
            meta = js["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice")
            prev = meta.get("chartPreviousClose") or meta.get("previousClose")
            if price is not None and prev and prev > 0:
                chg_pct = ((float(price) - float(prev)) / float(prev)) * 100.0
                results.append({
                    "Market": label,
                    "Price": round(float(price), 2),
                    "Chg_%": round(chg_pct, 2),
                })
        except Exception:
            pass
    return results


# ==============================================================================
# FYERS & NSE DATA FETCHERS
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
            if res.get("s") == "ok" and res.get("candles"):
                df = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
                df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
                return df
            msg_low = str(res.get("message", "")).lower()
            if ("rate" in msg_low or "limit" in msg_low) and attempt == 0:
                time.sleep(0.4)
                continue
            break
        except Exception:
            time.sleep(0.3)
    return pd.DataFrame()


def _fetch_nse_daily_fallback(short_symbol, days_back=120):
    try:
        end_date = datetime.now(IST)
        start_date = end_date - timedelta(days=days_back)
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://www.nseindia.com/get-quotes/equity?symbol={urllib.parse.quote(short_symbol)}",
        }
        sess = requests.Session()
        sess.get("https://www.nseindia.com", headers=headers, timeout=5)
        url = (
            f"https://www.nseindia.com/api/historical/cm/equity?symbol={urllib.parse.quote(short_symbol)}"
            f"&series=[%22EQ%22]&from={start_date.strftime('%d-%m-%Y')}&to={end_date.strftime('%d-%m-%Y')}"
        )
        resp = sess.get(url, headers=headers, timeout=8)
        if resp.status_code == 200:
            rows = resp.json().get("data", [])
            recs = []
            for r in rows:
                dt_str = r.get("CH_TIMESTAMP")
                if not dt_str:
                    continue
                dt_obj = datetime.strptime(dt_str, "%Y-%m-%d").replace(tzinfo=IST)
                recs.append({
                    "timestamp": int(dt_obj.timestamp()),
                    "open": float(r.get("CH_OPENING_PRICE", 0) or 0),
                    "high": float(r.get("CH_TRADE_HIGH_PRICE", 0) or 0),
                    "low": float(r.get("CH_TRADE_LOW_PRICE", 0) or 0),
                    "close": float(r.get("CH_CLOSING_PRICE", 0) or 0),
                    "volume": float(r.get("CH_TOT_TRADED_QTY", 0) or 0),
                    "datetime": dt_obj,
                })
            if recs:
                return pd.DataFrame(recs).sort_values("datetime").drop_duplicates(subset=["datetime"]).reset_index(drop=True)
    except Exception:
        pass
    return pd.DataFrame()


def _fetch_nse_n500_gainers(min_pct=2.0, max_pct=10.0, allowed_short_set=None):
    gainers = []
    try:
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.nseindia.com/market-data/live-equity-market",
        }
        sess = requests.Session()
        sess.get("https://www.nseindia.com", headers=headers, timeout=6)
        resp = sess.get("https://www.nseindia.com/api/equity-stockIndices?index=NIFTY%20500", headers=headers, timeout=8)
        if resp.status_code == 200:
            for row in resp.json().get("data", []):
                sym = str(row.get("symbol", "")).strip().upper()
                if sym in ("NIFTY 500", ""):
                    continue
                if allowed_short_set and sym not in allowed_short_set:
                    continue
                pchg = row.get("pChange")
                if pchg is None:
                    continue
                pchg = float(pchg)
                if min_pct <= pchg <= max_pct:
                    gainers.append({
                        "Symbol": sym,
                        "Fyers_Sym": f"NSE:{sym}-EQ",
                        "LTP": float(row.get("lastPrice", 0) or 0),
                        "Day_Chg_%": round(pchg, 2),
                    })
    except Exception:
        pass
    gainers.sort(key=lambda x: x["Day_Chg_%"], reverse=True)
    return gainers


# ==============================================================================
# CORE INDICATOR: SMF + MTF ORDER BLOCK APPROX (20, 50, 1.5, 20)
# Matches the TradingView script shown in the user's screenshot
# ==============================================================================
def compute_smf_mtf_indicator(
    df: pd.DataFrame,
    ema_fast: int = 20,
    ema_slow: int = 50,
    vol_mult: float = 1.5,
    lookback: int = 20,
) -> pd.DataFrame:
    if df is None or df.empty or len(df) < max(ema_slow, lookback) + 2:
        return pd.DataFrame()
    d = df.copy().sort_values("datetime").reset_index(drop=True)
    d["ema_fast"] = d["close"].ewm(span=ema_fast, adjust=False).mean()
    d["ema_slow"] = d["close"].ewm(span=ema_slow, adjust=False).mean()
    d["bull_ribbon"] = d["ema_fast"] > d["ema_slow"]
    d["prev_high"] = d["high"].shift(1).rolling(lookback).max()
    d["prev_low_ref"] = d["low"].shift(1)
    d["vol_sma20"] = d["volume"].rolling(20).mean()
    d["vol_ratio"] = (d["volume"] / d["vol_sma20"].replace(0, float("nan"))).fillna(1.0)
    d["vol_spike"] = d["vol_ratio"] > vol_mult
    d["br_signal"] = (d["close"] > d["prev_high"]) & d["bull_ribbon"] & d["vol_spike"]
    d["near_ob"] = (
        d["prev_low_ref"].notna()
        & (d["low"] <= d["ema_fast"] * 1.015)
        & (d["close"] >= d["ema_slow"] * 0.995)
    )
    d["bottom_entry"] = (
        d["bull_ribbon"]
        & (d["low"] <= d["ema_fast"] * 1.01)
        & (d["close"] > d["open"])
        & (d["close"] >= d["ema_fast"])
        & (d["vol_ratio"] >= 1.1)
    )
    return d


# ==============================================================================
# TAB 1: NIFTY & BANKNIFTY 15-MINUTE ANALYSIS (ONE ALERT PER 15m CANDLE)
# ==============================================================================
def analyze_index_15m_smf(fyers, index_label, index_symbol):
    df_15m = get_candles(fyers, index_symbol, "15", 10)
    if df_15m.empty or len(df_15m) < 55:
        return None
    df_ind = compute_smf_mtf_indicator(df_15m, ema_fast=20, ema_slow=50, vol_mult=1.5, lookback=20)
    if df_ind.empty:
        return None

    last = df_ind.iloc[-1]
    prev = df_ind.iloc[-2]
    bar_time = last["datetime"].strftime("%d-%b %H:%M")
    ltp = round(float(last["close"]), 2)
    ema20 = round(float(last["ema_fast"]), 2)
    ema50 = round(float(last["ema_slow"]), 2)
    bull_ribbon = bool(last["bull_ribbon"])
    br_sig = bool(last["br_signal"])
    vol_r = round(float(last["vol_ratio"]), 2)

    if br_sig:
        bias = "🟢 Bullish (BR Breakout)"
    elif bull_ribbon and ltp >= ema20:
        bias = "🟢 Bullish Ribbon"
    elif (not bull_ribbon) and ltp <= ema20:
        bias = "🔴 Bearish Ribbon"
    else:
        bias = "🟡 Sideways / Consolidation"

    # Simple OI S&R summary if available
    res_1, sup_1 = None, None
    try:
        oc = fyers.optionchain(data={"symbol": index_symbol, "strikecount": 10, "timestamp": ""})
        if oc.get("s") == "ok" and oc.get("data", {}).get("optionsChain"):
            strikes = {}
            for row in oc["data"]["optionsChain"]:
                ot = str(row.get("option_type", "")).upper()
                sk = row.get("strike_price")
                if ot in ("CE", "PE") and sk not in (None, -1, 0):
                    sk = float(sk)
                    strikes.setdefault(sk, {"CE_OICH": 0, "PE_OICH": 0})
                    if ot == "CE":
                        strikes[sk]["CE_OICH"] = int(row.get("oich", 0) or 0)
                    else:
                        strikes[sk]["PE_OICH"] = int(row.get("oich", 0) or 0)
            if strikes:
                res_1 = int(max(strikes.items(), key=lambda x: x[1]["CE_OICH"])[0])
                sup_1 = int(max(strikes.items(), key=lambda x: x[1]["PE_OICH"])[0])
    except Exception:
        pass

    return {
        "Index": index_label,
        "Candle_15m": bar_time,
        "Spot": ltp,
        "Signal": bias,
        "EMA_20": ema20,
        "EMA_50": ema50,
        "Vol_x": vol_r,
        "OI_Resistance": res_1 if res_1 else "-",
        "OI_Support": sup_1 if sup_1 else "-",
        "BR_Breakout": "YES" if br_sig else "No",
        "Prev_Close": round(float(prev["close"]), 2),
    }


def _bg_index_15m_worker():
    """Runs once per 15-minute slot during NSE live market (9:15–15:30 IST)."""
    while True:
        try:
            now_ist = datetime.now(IST)
            cfg = load_store()
            today_d = now_ist.strftime("%Y-%m-%d")
            token_ok = bool(cfg.get("access_token")) and (cfg.get("token_date") == today_d)
            in_market = (now_ist.weekday() < 5) and (dt_time(9, 15) <= now_ist.time() <= dt_time(15, 30))

            if cfg.get("bg_worker_enabled", True) and token_ok and in_market:
                fyers = fyersModel.FyersModel(
                    client_id=cfg["client_id"].strip(),
                    is_async=False,
                    token=cfg["access_token"].strip(),
                    log_path="",
                )
                state = load_alert_state()
                sent_set = set(state.get("sent_keys", []))
                slot_key = now_ist.strftime("%Y-%m-%d_%H") + f"_{now_ist.minute // 15}"

                for label, sym in [("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]:
                    dedup_key = f"IDX15M|{label}|{slot_key}"
                    if dedup_key in sent_set:
                        continue
                    res = analyze_index_15m_smf(fyers, label, sym)
                    if res:
                        tg_html = (
                            f"<b>📊 15m Live Analysis: {res['Index']}</b>\n"
                            f"Time: {res['Candle_15m']} | Spot: <b>{res['Spot']}</b>\n"
                            f"Signal: <b>{res['Signal']}</b>\n"
                            f"EMA 20/50: {res['EMA_20']} / {res['EMA_50']} | Vol: {res['Vol_x']}x\n"
                            f"OI S/R: {res['OI_Support']} / {res['OI_Resistance']}"
                        )
                        dispatch_unique_notification(
                            dedup_key,
                            cfg.get("telegram_bot_token", ""),
                            cfg.get("telegram_chat_id", ""),
                            cfg.get("ntfy_topic", ""),
                            tg_html,
                            f"{res['Index']} 15m: {res['Signal']}",
                            f"Spot {res['Spot']} | OI S/R {res['OI_Support']}/{res['OI_Resistance']}",
                            {
                                "time": now_ist.strftime("%I:%M %p"),
                                "stock": res["Index"],
                                "signal": res["Signal"],
                                "ltp": res["Spot"],
                            },
                            sent_set,
                            state,
                        )
                state["sent_keys"] = list(sent_set)
                state["last_bg_run"] = now_ist.strftime("%d-%b %I:%M:%S %p IST")
                save_alert_state(state)
        except Exception:
            pass

        now_sec = datetime.now(IST)
        sleep_secs = 900 - ((now_sec.minute % 15) * 60 + now_sec.second) + 5
        if sleep_secs < 15:
            sleep_secs += 900
        time.sleep(sleep_secs)


@st.cache_resource
def start_bg_worker():
    t = threading.Thread(target=_bg_index_15m_worker, daemon=True)
    t.start()
    return True


# ==============================================================================
# TAB 4: POST-MARKET NEWS HELPERS
# ==============================================================================
def classify_headline_sentiment(headline):
    low = headline.lower()
    b_score = sum(1 for w in BULLISH_WORDS if w in low)
    s_score = sum(1 for w in BEARISH_WORDS if w in low)
    if b_score > s_score:
        return "🟢 Bullish"
    elif s_score > b_score:
        return "🔴 Bearish"
    return "⚪ Neutral"


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_stock_news(symbol_name, days_window=3):
    try:
        query = urllib.parse.quote(f"{symbol_name} NSE stock news when:{days_window}d -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6)
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.content)
        cutoff_dt = datetime.now(IST) - timedelta(days=days_window)
        out = []
        for item in root.findall(".//item")[:8]:
            raw_title = item.find("title").text if item.find("title") is not None else ""
            rss_link = item.find("link").text if item.find("link") is not None else ""
            pub_raw = item.find("pubDate").text if item.find("pubDate") is not None else ""
            src_el = item.find("source")
            src_name = src_el.text.strip() if (src_el is not None and src_el.text) else ""
            if not raw_title:
                continue
            if any(b in f"{raw_title} {src_name} {rss_link}".lower() for b in BLOCKED_SOURCES):
                continue
            dt_pub = None
            pub_str = pub_raw
            if pub_raw:
                try:
                    dt_pub = parsedate_to_datetime(pub_raw).astimezone(IST)
                    if dt_pub < cutoff_dt:
                        continue
                    pub_str = dt_pub.strftime("%d-%b %I:%M %p")
                except Exception:
                    pass
            # Impact scoring
            tl = raw_title.lower()
            score = 1
            cats = []
            for cat, (kws, wt) in HIGH_IMPACT_KEYWORDS.items():
                if any(k in tl for k in kws):
                    score += wt
                    cats.append(cat)
            out.append({
                "title": raw_title,
                "source": src_name,
                "link": rss_link,
                "published": pub_str,
                "dt_obj": dt_pub,
                "sentiment": classify_headline_sentiment(raw_title),
                "impact_score": score,
                "catalyst": ", ".join(cats) if cats else "General",
                "post_market": bool(dt_pub and dt_pub.time() >= dt_time(15, 30)),
            })
        return out
    except Exception:
        return []


# ==============================================================================
# 1) FYERS LOGIN & TELEGRAM NOTIFICATION SETTINGS (SAME AS BEFORE)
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
        save_store(
            client_id, secret_key, redirect_uri, store["access_token"], store["token_date"],
            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""),
            store.get("ntfy_topic", ""), store.get("bg_worker_enabled", True),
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
            redirect_or_code = st.text_input("पायरी २: लॉगिननंतरची संपूर्ण Redirect URL (किंवा auth_code) येथे पेस्ट करा")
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
                            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""),
                            store.get("ntfy_topic", ""), store.get("bg_worker_enabled", True),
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
    bg_worker_in = st.checkbox("🤖 दर १५ मिनिटांनी Nifty/BankNifty ऑटो-अलर्ट सुरू ठेवा", value=bool(store.get("bg_worker_enabled", True)))
    col_n1, col_n2 = st.columns(2)
    with col_n1:
        if st.button("💾 Notification सेटिंग्ज सेव्ह करा"):
            save_store(
                store["client_id"], store["secret_key"], store["redirect_uri"],
                store["access_token"], store["token_date"],
                tg_token_in, tg_chat_in, ntfy_topic_in, bg_worker_in,
            )
            st.success("Notification सेटिंग्ज सेव्ह झाली!")
            st.rerun()
    with col_n2:
        if st.button("🔔 Test Notification पाठवा"):
            ok_tg, msg_tg = send_telegram_alert(tg_token_in, tg_chat_in, "🔔 <b>Bharat Market</b>: Telegram Test यशस्वी!")
            ok_pu, msg_pu = send_mobile_push_alert(ntfy_topic_in, "Bharat Market", "मोबाईल नोटिफिकेशन टेस्ट यशस्वी!")
            st.info(f"Telegram: {'✅ ' + msg_tg if ok_tg else '⚠️ ' + msg_tg} | Push: {'✅ ' + msg_pu if ok_pu else '⚠️ ' + msg_pu}")

start_bg_worker()

# ==============================================================================
# 2) GLOBAL MARKET PERFORMANCE (ALWAYS VISIBLE BEFORE TABS)
# ==============================================================================
st.markdown("### 🌍 Global Market Performance")
gm_data = fetch_global_market_performance()
if gm_data:
    cols_gm = st.columns(min(len(gm_data), 5))
    for idx_g, g in enumerate(gm_data):
        with cols_gm[idx_g % 5]:
            st.metric(label=g["Market"], value=f"{g['Price']:,.2f}", delta=f"{g['Chg_%']:+}%")
else:
    st.caption("Global market डेटा सध्या उपलब्ध नाही.")

st.divider()

# Load universes: Nifty 500 excluding F&O
fno_list = load_stock_universe("fno_stocks.csv")
n500_csv = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
n500_full = load_stock_universe(n500_csv)
fno_syms_set = {it[1] for it in fno_list}
n500_non_fno = [it for it in n500_full if it[1] not in fno_syms_set]

st.caption(f"Nifty 500 (एकूण): **{len(n500_full)}** | F&O वगळून Nifty 500: **{len(n500_non_fno)}**")

# ==============================================================================
# 3) VERTICAL TABS (4 CLEAN TABS AS REQUESTED)
# ==============================================================================
TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (15m Live Analysis + 1 Alert/15m)",
    "2️⃣ Nifty 500 Non-F&O Bullish Screener (Swing 2–3 Weeks + Intraday Tag + Bottom Entry)",
    "3️⃣ Today's 2%–10% Bullish Nifty 500 → Tomorrow Continuation?",
    "4️⃣ Post-Market Important Stock News",
]

selected_tab = st.radio(
    "विभाग निवडा:",
    TAB_OPTIONS,
    index=0,
    label_visibility="collapsed",
    key="main_nav_v3",
)

# ------------------------------------------------------------------------------
# TAB 1: NIFTY & BANKNIFTY (15m SMF + MTF ANALYSIS, 1 ALERT PER 15m)
# ------------------------------------------------------------------------------
if selected_tab == TAB_OPTIONS[0]:
    st.subheader("📈 टॅब १: Nifty 50 & BankNifty — 15m Live Analysis (दर १५ मिनिटांनी १ अलर्ट)")
    st.caption("SMF + MTF Order Block Approx (20, 50, 1.5, 20) लॉजिकवर दर १५ मिनिटांनी विश्लेषण करून Telegram वर फक्त एकदाच अलर्ट पाठवला जातो.")

    c_t1a, c_t1b = st.columns([2, 1])
    with c_t1a:
        auto_15m = st.toggle("🔄 दर १५ मिनिटांनी ऑटो-अपडेट सुरू ठेवा", value=True)
    with c_t1b:
        send_now_btn = st.button("⚡ आताच अपडेट + अलर्ट पाठवा", use_container_width=True)

    @st.fragment(run_every=900 if auto_15m else None)
    def render_tab1_indices():
        cur_st = load_store()
        tok = cur_st.get("access_token", "").strip()
        cid = cur_st.get("client_id", "").strip()
        if not tok or not cid:
            st.warning("⚠️ कृपया वर जाऊन Fyers Access Token जनरेट करा.")
            return

        fyers = fyersModel.FyersModel(client_id=cid, is_async=False, token=tok, log_path="")
        alert_st = load_alert_state()
        sent_set = set(alert_st.get("sent_keys", []))
        now_ist = datetime.now(IST)
        slot_key = now_ist.strftime("%Y-%m-%d_%H") + f"_{now_ist.minute // 15}"

        rows = []
        cols = st.columns(2)
        for i, (label, sym) in enumerate([("NIFTY 50", "NSE:NIFTY50-INDEX"), ("BANKNIFTY", "NSE:NIFTYBANK-INDEX")]):
            res = analyze_index_15m_smf(fyers, label, sym)
            with cols[i]:
                st.markdown(f"### {label}")
                if not res:
                    st.info("डेटा उपलब्ध नाही.")
                    continue
                st.metric("Spot LTP", f"{res['Spot']:,.2f}", res["Signal"])
                st.caption(
                    f"15m Candle: **{res['Candle_15m']}** | EMA 20/50: **{res['EMA_20']} / {res['EMA_50']}** | Vol: **{res['Vol_x']}x**"
                )
                st.caption(f"OI Support: **{res['OI_Support']}** | OI Resistance: **{res['OI_Resistance']}**")
                rows.append(res)

                dedup_key = f"IDX15M|{label}|{slot_key}"
                if send_now_btn or (now_ist.weekday() < 5 and dt_time(9, 15) <= now_ist.time() <= dt_time(15, 30)):
                    tg_html = (
                        f"<b>📊 15m Live Analysis: {res['Index']}</b>\n"
                        f"Time: {res['Candle_15m']} | Spot: <b>{res['Spot']}</b>\n"
                        f"Signal: <b>{res['Signal']}</b>\n"
                        f"EMA 20/50: {res['EMA_20']} / {res['EMA_50']} | Vol: {res['Vol_x']}x\n"
                        f"OI S/R: {res['OI_Support']} / {res['OI_Resistance']}"
                    )
                    dispatch_unique_notification(
                        dedup_key,
                        cur_st.get("telegram_bot_token", ""),
                        cur_st.get("telegram_chat_id", ""),
                        cur_st.get("ntfy_topic", ""),
                        tg_html,
                        f"{res['Index']} 15m: {res['Signal']}",
                        f"Spot {res['Spot']} | OI S/R {res['OI_Support']}/{res['OI_Resistance']}",
                        {"time": now_ist.strftime("%I:%M %p"), "stock": res["Index"], "signal": res["Signal"], "ltp": res["Spot"]},
                        sent_set,
                        alert_st,
                    )

        alert_st["sent_keys"] = list(sent_set)
        save_alert_state(alert_st)
        if rows:
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    render_tab1_indices()

# ------------------------------------------------------------------------------
# TAB 2: NIFTY 500 (EXCL. F&O) BULLISH SCREENER (SINGLE TABLE)
# Shows Swing/Intraday tag + Bottom Entry detection in the same list
# ------------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[1]:
    st.subheader("🚀 टॅब २: Nifty 500 (F&O वगळून) — 2–3 आठवड्यांसाठी Bullish यादी")
    st.caption(
        "SMF + MTF Order Block Approx (20, 50, 1.5, 20) वापरून फक्त **Bullish** स्टॉक्स. "
        "एकाच यादीत **Swing / Intraday योग्य प्रकार** आणि **Bottom Entry** दाखवली आहे."
    )

    c_s1, c_s2, c_s3 = st.columns(3)
    with c_s1:
        s_vol_mult = st.slider("Volume Spike (x)", 1.0, 3.0, 1.3, 0.1, key="t2_vol")
    with c_s2:
        s_cap = st.slider("किती Non-F&O स्टॉक्स स्कॅन करायचे? (API Safe)", 20, len(n500_non_fno) or 20, min(60, len(n500_non_fno) or 20), 10, key="t2_cap")
    with c_s3:
        s_notify = st.checkbox("📲 नवीन Bottom Entry / BR साठी Telegram अलर्ट पाठवा", value=True, key="t2_tg")

    if st.button("🚀 Nifty 500 (Non-F&O) Bullish स्कॅन सुरू करा", type="primary", use_container_width=True):
        cur_st = load_store()
        tok = cur_st.get("access_token", "").strip()
        cid = cur_st.get("client_id", "").strip()
        fyers = fyersModel.FyersModel(client_id=cid, is_async=False, token=tok, log_path="") if (tok and cid) else None

        pool = n500_non_fno[:s_cap]
        prog = st.progress(0)
        stat = st.empty()
        results = []

        alert_st = load_alert_state()
        sent_set = set(alert_st.get("sent_keys", []))

        for idx, (f_sym, s_name, sec) in enumerate(pool):
            prog.progress((idx + 1) / max(len(pool), 1))
            stat.caption(f"स्कॅन सुरू: {idx + 1}/{len(pool)} — {s_name}")
            df_d = get_candles(fyers, f_sym, "D", 140) if fyers else pd.DataFrame()
            if df_d.empty:
                df_d = _fetch_nse_daily_fallback(s_name, days_back=140)
            if df_d.empty:
                continue

            df_ind = compute_smf_mtf_indicator(df_d, ema_fast=20, ema_slow=50, vol_mult=s_vol_mult, lookback=20)
            if df_ind.empty:
                continue
            last = df_ind.iloc[-1]
            prev = df_ind.iloc[-2]
            if not bool(last["bull_ribbon"]):
                continue

            ltp = float(last["close"])
            day_chg = ((ltp - float(prev["close"])) / max(float(prev["close"]), 1e-9)) * 100.0
            is_br = bool(last["br_signal"])
            is_bottom = bool(last["bottom_entry"])
            near_ob = bool(last["near_ob"])

            if not (is_br or is_bottom or (near_ob and ltp >= float(last["ema_fast"]))):
                continue

            # Single-list classification: Swing vs Intraday suitability
            if is_br and float(last["vol_ratio"]) >= 1.6 and day_chg >= 1.5:
                suitability = "Swing (2–3W) + Intraday"
            elif is_bottom or near_ob:
                suitability = "Swing (2–3W)"
            else:
                suitability = "Intraday"

            entry_type = "🟢 Bottom Entry" if is_bottom else ("🚀 BR Breakout" if is_br else "📈 Trend Pullback")
            tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}"

            results.append({
                "Stock": s_name,
                "Sector": sec,
                "Trade_Type": suitability,
                "Entry_Signal": entry_type,
                "Bottom_Entry": "YES" if is_bottom else "No",
                "LTP": round(ltp, 2),
                "Day_Chg_%": round(day_chg, 2),
                "EMA_20": round(float(last["ema_fast"]), 2),
                "EMA_50": round(float(last["ema_slow"]), 2),
                "Vol_x": round(float(last["vol_ratio"]), 2),
                "Chart": tv_url,
            })

            if s_notify and (is_bottom or is_br):
                d_key = f"T2|{s_name}|{entry_type}|{today_str}"
                tg_html = (
                    f"<b>{entry_type}: {s_name}</b> ({suitability})\n"
                    f"LTP: <b>₹{round(ltp, 2)}</b> ({round(day_chg, 2):+}%) | Vol: {round(float(last['vol_ratio']), 2)}x\n"
                    f"<a href='{tv_url}'>Open Chart</a>"
                )
                dispatch_unique_notification(
                    d_key,
                    cur_st.get("telegram_bot_token", ""),
                    cur_st.get("telegram_chat_id", ""),
                    cur_st.get("ntfy_topic", ""),
                    tg_html,
                    f"{entry_type}: {s_name}",
                    f"{suitability} | ₹{round(ltp, 2)}",
                    {"time": datetime.now(IST).strftime("%I:%M %p"), "stock": s_name, "signal": entry_type, "ltp": round(ltp, 2)},
                    sent_set,
                    alert_st,
                )

        prog.empty()
        stat.empty()
        alert_st["sent_keys"] = list(sent_set)
        save_alert_state(alert_st)
        results.sort(key=lambda x: (x["Bottom_Entry"] == "YES", x["Vol_x"]), reverse=True)
        st.session_state["t2_results"] = results

    if "t2_results" in st.session_state:
        res_list = st.session_state["t2_results"]
        if res_list:
            st.success(f"🎯 {len(res_list)} Bullish स्टॉक्स सापडले (Non-F&O Nifty 500):")
            st.dataframe(
                pd.DataFrame(res_list),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्याच्या निकषांनुसार कोणताही Bullish स्टॉक आढळला नाही.")

# ------------------------------------------------------------------------------
# TAB 3: TODAY'S 2%–10% BULLISH NIFTY 500 -> TOMORROW CONTINUATION ANALYSIS
# ------------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("🔮 टॅब ३: आज 2%–10% Bullish झालेले Nifty 500 स्टॉक्स → उद्या Continue होतील का?")
    st.caption("SMF + MTF (20/50 EMA Ribbon, Close Near Day High, Volume Surge, BR Breakout) वापरून उद्याच्या सातत्याची शक्यता दाखवते.")

    c3_1, c3_2 = st.columns(2)
    with c3_1:
        t3_range = st.slider("आजची Bullish मूव्ह रेंज (%)", 1.0, 15.0, (2.0, 10.0), 0.5, key="t3_rng")
    with c3_2:
        t3_max = st.slider("कमाल किती स्टॉक्स तपासायचे? (API Safe)", 5, 25, 12, 1, key="t3_max")

    if st.button("🔮 उद्या Continue Bullish होणारे स्टॉक्स तपासा", type="primary", use_container_width=True):
        cur_st = load_store()
        tok = cur_st.get("access_token", "").strip()
        cid = cur_st.get("client_id", "").strip()
        fyers = fyersModel.FyersModel(client_id=cid, is_async=False, token=tok, log_path="") if (tok and cid) else None

        n500_syms = {it[1] for it in n500_full}
        gainers = _fetch_nse_n500_gainers(min_pct=t3_range[0], max_pct=t3_range[1], allowed_short_set=n500_syms)[:t3_max]
        out_rows = []
        prog = st.progress(0)
        stat = st.empty()

        for i, g in enumerate(gainers):
            prog.progress((i + 1) / max(len(gainers), 1))
            s_name = g["Symbol"]
            stat.caption(f"तपासत आहे: {i + 1}/{len(gainers)} — {s_name}")
            df_d = get_candles(fyers, g["Fyers_Sym"], "D", 140) if fyers else pd.DataFrame()
            if df_d.empty:
                df_d = _fetch_nse_daily_fallback(s_name, days_back=140)
            if df_d.empty:
                continue

            df_ind = compute_smf_mtf_indicator(df_d, ema_fast=20, ema_slow=50, vol_mult=1.5, lookback=20)
            if df_ind.empty:
                continue
            last = df_ind.iloc[-1]
            rng = float(last["high"]) - float(last["low"])
            close_pos = (float(last["close"]) - float(last["low"])) / rng if rng > 0 else 0.5
            vol_r = float(last["vol_ratio"])
            bull_ribbon = bool(last["bull_ribbon"])
            br_sig = bool(last["br_signal"])

            score = 0
            reasons = []
            if bull_ribbon:
                score += 30
                reasons.append("Bull Ribbon (20>50)")
            if br_sig:
                score += 25
                reasons.append("BR Breakout")
            if close_pos >= 0.70:
                score += 25
                reasons.append("Strong Close near High")
            if vol_r >= 1.5:
                score += 20
                reasons.append(f"Vol {round(vol_r, 2)}x")

            if score >= 70:
                verdict = "🟢 Continue Bullish (उच्च शक्यता)"
            elif score >= 45:
                verdict = "🟡 Watch / Pullback वर Entry"
            else:
                verdict = "🔴 Profit Booking शक्यता"

            out_rows.append({
                "Stock": s_name,
                "Today_Chg_%": g["Day_Chg_%"],
                "LTP": round(float(last["close"]), 2),
                "Continuation_Score": f"{score}%",
                "Tomorrow_View": verdict,
                "Vol_x": round(vol_r, 2),
                "Close_Pos_%": round(close_pos * 100, 1),
                "Reasons": " | ".join(reasons) if reasons else "Weak Follow-through",
                "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
            })

        prog.empty()
        stat.empty()
        out_rows.sort(key=lambda x: int(x["Continuation_Score"].replace("%", "")), reverse=True)
        st.session_state["t3_results"] = out_rows

    if "t3_results" in st.session_state:
        rows_t3 = st.session_state["t3_results"]
        if rows_t3:
            st.success(f"✅ {len(rows_t3)} आजच्या 2%–10% Bullish स्टॉक्सचे उद्यासाठी विश्लेषण:")
            st.dataframe(
                pd.DataFrame(rows_t3),
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्या 2%–10% रेंजमधील Nifty 500 Bullish स्टॉक्स मिळाले नाहीत.")

# ------------------------------------------------------------------------------
# TAB 4: POST-MARKET IMPORTANT STOCK NEWS
# ------------------------------------------------------------------------------
elif selected_tab == TAB_OPTIONS[3]:
    st.subheader("📰 टॅब ४: मार्केट बंद झाल्यानंतरच्या महत्त्वाच्या स्टॉक बातम्या (Post-Market News)")
    st.caption("प्रत्येक दिवशी मार्केट बंद झाल्यानंतर (3:30 PM नंतर) आलेल्या आणि पुढच्या दिवसावर परिणाम करू शकणाऱ्या बातम्या.")

    n_c1, n_c2 = st.columns(2)
    with n_c1:
        n_limit = st.slider("किती Nifty 500 स्टॉक्सच्या बातम्या तपासायच्या?", 20, 150, 50, 10, key="t4_lim")
    with n_c2:
        only_post = st.checkbox("फक्त 3:30 PM नंतरच्या बातम्या दाखवा (Post-Market)", value=False, key="t4_post")

    if st.button("📰 महत्त्वाच्या बातम्या शोधा", type="primary", use_container_width=True):
        target = n500_full[:n_limit]
        hits = []
        prog = st.progress(0)
        stat = st.empty()

        def _fetch_one(it):
            _, s_name, sec = it
            items = fetch_stock_news(s_name, days_window=3)
            if only_post:
                items = [x for x in items if x["post_market"]]
            if not items:
                return None
            top = sorted(items, key=lambda x: x["impact_score"], reverse=True)[0]
            if top["impact_score"] < 2:
                return None
            return {
                "Stock": s_name,
                "Sector": sec,
                "Impact": top["impact_score"],
                "Sentiment": top["sentiment"],
                "Catalyst": top["catalyst"],
                "Published_IST": top["published"],
                "Headline": top["title"],
                "Source": top["source"],
                "Link": top["link"],
            }

        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = [ex.submit(_fetch_one, it) for it in target]
            done = 0
            for f in as_completed(futs):
                done += 1
                if done % 5 == 0 or done == len(target):
                    prog.progress(done / len(target))
                    stat.caption(f"बातम्या तपासत आहे: {done}/{len(target)}")
                r = f.result()
                if r:
                    hits.append(r)

        prog.empty()
        stat.empty()
        hits.sort(key=lambda x: x["Impact"], reverse=True)
        st.session_state["t4_news"] = hits

    if "t4_news" in st.session_state:
        n_list = st.session_state["t4_news"]
        if n_list:
            st.success(f"🔥 {len(n_list)} स्टॉक्ससाठी महत्त्वाच्या बातम्या सापडल्या:")
            st.dataframe(
                pd.DataFrame(n_list),
                column_config={"Link": st.column_config.LinkColumn("Read", display_text="Open News")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्या दिलेल्या निकषांनुसार नवीन पोस्ट-मार्केट बातमी आढळली नाही.")
