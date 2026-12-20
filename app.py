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

# Disable Streamlit's built-in screen dimming/fading + Vertical Stacked Tabs + Compact Heading Sizes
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

    /* Make all headings more compact */
    .stApp h1 {
        font-size: 1.35rem !important;
        line-height: 1.3 !important;
        margin-bottom: 0.35rem !important;
    }
    .stApp h2 {
        font-size: 1.12rem !important;
        line-height: 1.3 !important;
        margin-bottom: 0.3rem !important;
    }
    .stApp h3 {
        font-size: 1.0rem !important;
        line-height: 1.3 !important;
        margin-bottom: 0.25rem !important;
    }
    .stApp h4 {
        font-size: 0.92rem !important;
        line-height: 1.25 !important;
        margin-bottom: 0.2rem !important;
    }

    /* Vertical stacked navigation buttons styling */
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

st.markdown("<div style='font-size:1.25rem; font-weight:700; margin-bottom:0.25rem;'>📊 भारत मार्केट</div>", unsafe_allow_html=True)

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
ALERT_STATE_FILE = "bg_alerts_state.json"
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

HIGH_IMPACT_KEYWORDS = {
    "order win / contract": (["order", "wins", "won", "bagged", "contract", "mou", "partnership", "deal", "awarded"], 3),
    "earnings / results": (["q1", "q2", "q3", "q4", "profit", "revenue", "ebitda", "results", "earnings", "margin", "guidance"], 3),
    "regulatory / usfda / sebi": (["usfda", "sebi", "rbi", "approval", "approved", "clearance", "penalty", "fine", "notice", "raid", "probe", "ban", "show cause"], 4),
    "corporate action / m&a": (["dividend", "bonus", "buyback", "split", "acquisition", "acquire", "merger", "demerger", "stake buy", "fund raise", "qip"], 3),
    "brokerage rating / target": (["upgrade", "downgrade", "target raised", "target cut", "outperform", "buy rating", "sell rating", "overweight", "underweight"], 2),
    "management / governance": (["resign", "resignation", "ceo", "cfo", "md", "appointed", "fraud", "default", "fire"], 3),
}

BLOCKED_SOURCES = ["upstox", "groww", "angelone", "5paisa", "zerodha", "icicidirect", "hdfcsec"]

SECTORIAL_INDICES_CONFIG = [
    {
        "name": "Nifty Bank",
        "symbol": "NSE:NIFTYBANK-INDEX",
        "keywords": ["bank", "banking"],
        "leaders": ["HDFCBANK", "ICICIBANK", "SBIN", "AXISBANK", "KOTAKBANK", "INDUSINDBK", "BANKBARODA", "PNB", "FEDERALBNK", "IDFCFIRSTB", "AUBANK", "CANBK"],
    },
    {
        "name": "Nifty IT",
        "symbol": "NSE:NIFTYIT-INDEX",
        "keywords": ["it", "software", "technology"],
        "leaders": ["TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM", "MPHASIS", "PERSISTENT", "COFORGE", "LTTS"],
    },
    {
        "name": "Nifty Auto",
        "symbol": "NSE:NIFTYAUTO-INDEX",
        "keywords": ["auto", "automobile"],
        "leaders": ["M&M", "MARUTI", "TATAMOTORS", "BAJAJ-AUTO", "EICHERMOT", "TVSMOTOR", "HEROMOTOCO", "ASHOKLEY", "BHARATFORG", "MOTHERSON", "BALKRISIND"],
    },
    {
        "name": "Nifty Pharma",
        "symbol": "NSE:NIFTYPHARMA-INDEX",
        "keywords": ["pharma", "healthcare", "health"],
        "leaders": ["SUNPHARMA", "CIPLA", "DRREDDY", "DIVISLAB", "LUPIN", "AUROPHARMA", "TORNTPHARM", "ALKEM", "ZYDUSLIFE", "BIOCON", "GLENMARK"],
    },
    {
        "name": "Nifty Metal",
        "symbol": "NSE:NIFTYMETAL-INDEX",
        "keywords": ["metal", "mining", "steel"],
        "leaders": ["TATASTEEL", "HINDALCO", "JSWSTEEL", "VEDL", "JINDALSTEL", "NMDC", "SAIL", "NATIONALUM", "HINDCOPPER", "HINDZINC"],
    },
    {
        "name": "Nifty FMCG",
        "symbol": "NSE:NIFTYFMCG-INDEX",
        "keywords": ["fmcg", "consumer", "staples"],
        "leaders": ["ITC", "HINDUNILVR", "NESTLEIND", "BRITANNIA", "TATACONSUM", "GODREJCP", "DABUR", "MARICO", "COLPAL", "VBL", "UBL", "RADICO"],
    },
    {
        "name": "Nifty Energy",
        "symbol": "NSE:NIFTYENERGY-INDEX",
        "keywords": ["energy", "oil", "gas", "power"],
        "leaders": ["RELIANCE", "NTPC", "ONGC", "POWERGRID", "BPCL", "IOC", "GAIL", "TATAPOWER", "ADANIPOWER", "ADANIGREEN", "COALINDIA"],
    },
    {
        "name": "Nifty Realty",
        "symbol": "NSE:NIFTYREALTY-INDEX",
        "keywords": ["realty", "real estate", "construction"],
        "leaders": ["DLF", "MACROTECH", "GODREJPROP", "OBEROIRLTY", "PRESTIGE", "PHOENIXLTD", "BRIGADE", "SOBHA"],
    },
    {
        "name": "Nifty Fin Service",
        "symbol": "NSE:FINNIFTY-INDEX",
        "keywords": ["financial", "finance", "nbfc", "insurance"],
        "leaders": ["HDFCBANK", "ICICIBANK", "BAJFINANCE", "BAJAJFINSV", "SBIN", "SHRIRAMFIN", "CHOLAFIN", "JIOFIN", "MUTHOOTFIN", "SBILIFE", "HDFCLIFE", "PFC", "RECLTD"],
    },
    {
        "name": "Nifty PSU Bank",
        "symbol": "NSE:NIFTYPSUBANK-INDEX",
        "keywords": ["psu bank"],
        "leaders": ["SBIN", "BANKBARODA", "PNB", "CANBK", "UNIONBANK", "INDIANB", "IOB", "BANKINDIA"],
    },
    {
        "name": "Nifty Infra",
        "symbol": "NSE:NIFTYINFRA-INDEX",
        "keywords": ["infra", "infrastructure", "capital goods", "cement"],
        "leaders": ["LT", "BHARTIARTL", "ULTRACEMCO", "GRASIM", "ADANIPORTS", "SIEMENS", "ABB", "BEL", "HAL", "CUMMINSIND", "AMBUJACEM"],
    },
    {
        "name": "Nifty Media",
        "symbol": "NSE:NIFTYMEDIA-INDEX",
        "keywords": ["media", "entertainment"],
        "leaders": ["ZEEL", "SUNTV", "PVRINOX", "NETWORK18", "NAZARA", "SAREGAMA"],
    },
]

if "screener_results" not in st.session_state:
    st.session_state["screener_results"] = None

if "news_results" not in st.session_state:
    st.session_state["news_results"] = None

if "backtest_results" not in st.session_state:
    st.session_state["backtest_results"] = None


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
        "bg_scan_full_day": True,
    }
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                for k in [
                    "client_id", "secret_key", "redirect_uri", "access_token", "token_date",
                    "telegram_bot_token", "telegram_chat_id", "ntfy_topic",
                    "bg_worker_enabled", "bg_scan_full_day"
                ]:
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
    bg_scan_full_day=True,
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
            "bg_scan_full_day": bool(bg_scan_full_day),
        }, f)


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


def classify_headline_sentiment(headline):
    low = headline.lower()
    b_score = sum(1 for w in BULLISH_WORDS if w in low)
    s_score = sum(1 for w in BEARISH_WORDS if w in low)
    if b_score > s_score:
        return "🟢 Bullish", b_score - s_score
    elif s_score > b_score:
        return "🔴 Bearish", s_score - b_score
    return "⚪ Neutral", 0


def evaluate_next_day_news_impact(news_items):
    if not news_items:
        return 0, "Neutral", "General News", "Low"

    now_ist = datetime.now(IST)
    total_score = 0.0
    bull_pts = 0
    bear_pts = 0
    matched_catalysts = set()

    for idx_n, item in enumerate(news_items[:6]):
        title_low = item["title"].lower()
        sent = item["sentiment"]
        if "Bullish" in sent:
            bull_pts += 2
        elif "Bearish" in sent:
            bear_pts += 2

        cat_score = 1
        for cat_label, (kw_list, weight) in HIGH_IMPACT_KEYWORDS.items():
            if any(k in title_low for k in kw_list):
                matched_catalysts.add(cat_label)
                cat_score += weight

        recency_mult = 1.0
        dt_obj = item.get("dt_obj")
        if dt_obj is not None:
            age_hours = (now_ist - dt_obj).total_seconds() / 3600.0
            if age_hours <= 18:
                recency_mult = 2.2
            elif age_hours <= 36:
                recency_mult = 1.6
            elif age_hours <= 72:
                recency_mult = 1.1
            else:
                recency_mult = 0.7

        if idx_n == 0:
            total_score += cat_score * recency_mult * 1.5
        else:
            total_score += cat_score * recency_mult * 0.6

    if bull_pts > bear_pts:
        expected_move = "🟢 Gap-Up / Bullish Focus"
    elif bear_pts > bull_pts:
        expected_move = "🔴 Gap-Down / Bearish Focus"
    else:
        expected_move = "🟡 High Volatility / Watch"

    if total_score >= 12:
        impact_level = "🔥 Very High Impact"
    elif total_score >= 7:
        impact_level = "⚡ High Impact"
    elif total_score >= 4:
        impact_level = "📌 Moderate Impact"
    else:
        impact_level = "⚪ Low"

    catalyst_str = ", ".join(sorted(matched_catalysts)) if matched_catalysts else "Market / Sector Update"
    return round(total_score, 1), expected_move, catalyst_str, impact_level


def build_readable_link(clean_title, source_name, rss_link):
    search_q = urllib.parse.quote(f"{clean_title} {source_name}")
    english_article_url = f"https://www.google.com/search?q={search_q}&tbm=nws"
    if rss_link and "news.google.com" not in rss_link:
        english_article_url = rss_link
    return english_article_url


@st.cache_data(ttl=1800)
def fetch_stock_news(symbol_name, days_window=7):
    try:
        query = urllib.parse.quote(f"{symbol_name} stock market news when:{days_window}d -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6)
        if resp.status_code == 200:
            root = ET.fromstring(resp.content)
            items = root.findall(".//item")[:10]
            now_ist = datetime.now(IST)
            cutoff_dt = now_ist - timedelta(days=days_window)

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

                pub_ist_str = pub_raw
                dt_pub_parsed = None
                if pub_raw:
                    try:
                        dt_pub = parsedate_to_datetime(pub_raw).astimezone(IST)
                        if dt_pub < cutoff_dt:
                            continue
                        dt_pub_parsed = dt_pub
                        pub_ist_str = dt_pub.strftime("%a, %d-%b %I:%M %p")
                    except Exception:
                        pass

                sentiment_label, _ = classify_headline_sentiment(raw_title)
                eng_link = build_readable_link(raw_title, source_name, rss_link)

                news_list.append({
                    "title": raw_title,
                    "source": source_name,
                    "link": rss_link,
                    "published": pub_ist_str,
                    "dt_obj": dt_pub_parsed,
                    "sentiment": sentiment_label,
                    "eng_link": eng_link,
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
            ("MPHASIS", "IT"),
            ("RADICO", "Consumer Goods"),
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


def build_deduplicated_combined_universe(fno_list, n500_list):
    fno_map = {sym: (sym, sname, sec) for sym, sname, sec in fno_list}
    n500_map = {sym: (sym, sname, sec) for sym, sname, sec in n500_list}

    combined = []
    seen = set()

    for sym, (f_sym, sname, sec) in fno_map.items():
        if sym in seen:
            continue
        seen.add(sym)
        src_tag = "F&O + N500" if sym in n500_map else "F&O"
        combined.append((f_sym, sname, sec, src_tag))

    for sym, (n_sym, sname, sec) in n500_map.items():
        if sym in seen:
            continue
        seen.add(sym)
        combined.append((n_sym, sname, sec, "Nifty 500"))

    return combined


def _fetch_nse_daily_candles_fallback(short_symbol, days_back=65, end_dt=None):
    """
    Fetches historical daily OHLCV candles directly from NSE equity historical API
    when Fyers daily API limit (-360) is exhausted or Fyers history returns empty.
    """
    try:
        end_date = end_dt if end_dt is not None else datetime.now(IST)
        start_date = end_date - timedelta(days=days_back)
        from_str = start_date.strftime("%d-%m-%Y")
        to_str = end_date.strftime("%d-%m-%Y")

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": f"https://www.nseindia.com/get-quotes/equity?symbol={urllib.parse.quote(short_symbol)}",
        }
        sess = requests.Session()
        sess.get("https://www.nseindia.com", headers=headers, timeout=6)
        url = (
            f"https://www.nseindia.com/api/historical/cm/equity?symbol={urllib.parse.quote(short_symbol)}"
            f"&series=[%22EQ%22]&from={from_str}&to={to_str}"
        )
        resp = sess.get(url, headers=headers, timeout=10)
        if resp.status_code == 200:
            payload = resp.json()
            rows = payload.get("data", [])
            if rows:
                records = []
                for r in rows:
                    dt_str = r.get("CH_TIMESTAMP")
                    if not dt_str:
                        continue
                    dt_obj = datetime.strptime(dt_str, "%Y-%m-%d").replace(tzinfo=IST)
                    records.append({
                        "timestamp": int(dt_obj.timestamp()),
                        "open": float(r.get("CH_OPENING_PRICE", 0) or 0),
                        "high": float(r.get("CH_TRADE_HIGH_PRICE", 0) or 0),
                        "low": float(r.get("CH_TRADE_LOW_PRICE", 0) or 0),
                        "close": float(r.get("CH_CLOSING_PRICE", 0) or 0),
                        "volume": float(r.get("CH_TOT_TRADED_QTY", 0) or 0),
                        "datetime": dt_obj,
                    })
                if records:
                    df = pd.DataFrame(records).sort_values("datetime").drop_duplicates(subset=["datetime"]).reset_index(drop=True)
                    return df
    except Exception:
        pass
    return pd.DataFrame()


def get_candles(fyers, symbol, resolution, days_back, end_dt=None):
    end_date = end_dt if end_dt is not None else datetime.now(IST)
    start_date = end_date - timedelta(days=days_back)
    data = {
        "symbol": symbol,
        "resolution": resolution,
        "date_format": "1",
        "range_from": start_date.strftime("%Y-%m-%d"),
        "range_to": end_date.strftime("%Y-%m-%d"),
        "cont_flag": "1"
    }
    for attempt in range(3):
        try:
            res = fyers.history(data=data)
            if res.get("s") == "ok" and "candles" in res and len(res["candles"]) > 0:
                df = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
                df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
                return df
            msg_low = str(res.get("message", "")).lower()
            if ("rate" in msg_low or "limit" in msg_low or "many" in msg_low) and attempt < 2:
                time.sleep(0.45 * (attempt + 1))
                continue
            break
        except Exception:
            if attempt < 2:
                time.sleep(0.35 * (attempt + 1))
    return pd.DataFrame()


def get_closed_5m_df(df_5m):
    if df_5m is None or df_5m.empty or len(df_5m) < 3:
        return pd.DataFrame()
    now_ist = datetime.now(IST)
    last_bar_start = df_5m["datetime"].iloc[-1]
    if (now_ist - last_bar_start) < timedelta(minutes=5):
        return df_5m.iloc[:-1].reset_index(drop=True)
    return df_5m.reset_index(drop=True)


def compute_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50.0)


def detect_candle_pattern_on_bar(c_prev, c_cur, avg_range=None):
    o0, h0, l0, cl0 = float(c_prev["open"]), float(c_prev["high"]), float(c_prev["low"]), float(c_prev["close"])
    o1, h1, l1, cl1 = float(c_cur["open"]), float(c_cur["high"]), float(c_cur["low"]), float(c_cur["close"])

    total_range = h1 - l1
    if total_range <= 0:
        return None, None


def compute_next_sr_levels(df_daily, ltp):
    """Computes nearest Support below LTP and nearest Resistance above LTP from daily Pivot/R1/R2/S1/S2 and PDH/PDL."""
    if df_daily is None or df_daily.empty or len(df_daily) < 2 or ltp <= 0:
        return None, None
    prev = df_daily.iloc[-2]
    yh, yl, yc = float(prev["high"]), float(prev["low"]), float(prev["close"])
    pp = (yh + yl + yc) / 3.0
    r1 = 2 * pp - yl
    s1 = 2 * pp - yh
    r2 = pp + (yh - yl)
    s2 = pp - (yh - yl)
    r3 = yh + 2 * (pp - yl)
    s3 = yl - 2 * (yh - pp)

    recent_high = float(df_daily["high"].iloc[-6:-1].max()) if len(df_daily) >= 6 else yh
    recent_low = float(df_daily["low"].iloc[-6:-1].min()) if len(df_daily) >= 6 else yl

    candidates = [yh, yl, yc, pp, r1, r2, r3, s1, s2, s3, recent_high, recent_low]
    supports_below = sorted({round(v, 2) for v in candidates if 0 < v < ltp * 0.998}, reverse=True)
    res_above = sorted({round(v, 2) for v in candidates if v > ltp * 1.002})

    next_sup = supports_below[0] if supports_below else round(ltp * 0.985, 2)
    next_res = res_above[0] if res_above else round(ltp * 1.015, 2)
    return next_sup, next_res


def detect_sr_candlestick_pattern_with_accuracy(
    df_daily,
    df_intraday=None,
    timeframe_label="1D",
    tol_pct=0.8,
    min_accuracy_pct=60.0,
):
    """
    Detects Bullish/Bearish Candlestick patterns strictly at Support or Resistance.
    Filters out false patterns using volume, body/wick ratio, and close-position checks.
    Computes an Accuracy / Reliability % score for each pattern.
    Strictly separates timeframe: pass df_intraday=None for 1D Swing Trade.
    """
    df_src = df_intraday if (timeframe_label == "5m" and df_intraday is not None and not df_intraday.empty) else df_daily
    if df_src is None or df_src.empty or len(df_src) < 12:
        return None
    if df_daily is None or df_daily.empty or len(df_daily) < 5:
        return None

    c_prev = df_src.iloc[-2]
    c_cur = df_src.iloc[-1]
    ltp = float(c_cur["close"])
    cur_open = float(c_cur["open"])
    cur_high = float(c_cur["high"])
    cur_low = float(c_cur["low"])
    cur_vol = float(c_cur["volume"])

    total_range = cur_high - cur_low
    if total_range <= 0 or ltp <= 0:
        return None

    # Average range & volume for false-pattern filtering
    recent_slice = df_src.iloc[-11:-1]
    avg_range = float((recent_slice["high"] - recent_slice["low"]).mean())
    avg_vol = float(recent_slice["volume"].mean())
    vol_ratio = round(cur_vol / avg_vol, 2) if avg_vol > 0 else 1.0

    # Strict false pattern filter: reject tiny doji/low-volatility noise bars
    if avg_range > 0 and total_range < avg_range * 0.75:
        return None

    pat_bias, pat_name = detect_candle_pattern_on_bar(c_prev, c_cur, avg_range=avg_range)
    if not pat_bias or not pat_name:
        return None

    # Compute Support & Resistance levels from Daily OHLC + Pivots
    prev_d = df_daily.iloc[-2]
    yh, yl, yc = float(prev_d["high"]), float(prev_d["low"]), float(prev_d["close"])
    pp = (yh + yl + yc) / 3.0
    r1, s1 = 2 * pp - yl, 2 * pp - yh
    r2, s2 = pp + (yh - yl), pp - (yh - yl)

    sr_levels = [
        ("PDH", yh, "Resistance"),
        ("PDL", yl, "Support"),
        ("Pivot PP", pp, "Both"),
        ("R1", r1, "Resistance"),
        ("S1", s1, "Support"),
        ("R2", r2, "Resistance"),
        ("S2", s2, "Support"),
    ]

    matched_level = None
    for lbl, lvl, kind in sr_levels:
        if lvl <= 0:
            continue
        tol_pts = lvl * (tol_pct / 100.0)
        if pat_bias == "Bullish" and kind in ("Support", "Both") and abs(cur_low - lvl) <= tol_pts and ltp >= lvl * 0.996:
            matched_level = (lbl, round(lvl, 2), "Support")
            break
        if pat_bias == "Bearish" and kind in ("Resistance", "Both") and abs(cur_high - lvl) <= tol_pts and ltp <= lvl * 1.004:
            matched_level = (lbl, round(lvl, 2), "Resistance")
            break

    if not matched_level:
        return None

    # Calculate Pattern Accuracy % (False-pattern weighted scoring)
    body = abs(ltp - cur_open)
    body_ratio = body / total_range
    close_pos = (ltp - cur_low) / total_range
    dir_close_ok = close_pos >= 0.72 if pat_bias == "Bullish" else close_pos <= 0.28

    # Reject weak counter-direction closes (false patterns)
    if not dir_close_ok:
        return None

    score = 45.0
    if "Engulfing" in pat_name or "Marubozu" in pat_name:
        score += 18.0
    else:
        score += 12.0

    if vol_ratio >= 1.5:
        score += 20.0
    elif vol_ratio >= 1.15:
        score += 12.0
    else:
        # Low volume patterns are prone to being false
        score -= 10.0

    if body_ratio >= 0.55:
        score += 10.0
    if (pat_bias == "Bullish" and close_pos >= 0.80) or (pat_bias == "Bearish" and close_pos <= 0.20):
        score += 7.0

    accuracy_pct = round(min(96.0, max(0.0, score)), 1)
    if accuracy_pct < min_accuracy_pct:
        return None

    next_sup, next_res = compute_next_sr_levels(df_daily, ltp)
    bar_time = c_cur["datetime"].strftime("%d-%b %H:%M") if timeframe_label == "5m" else c_cur["datetime"].strftime("%d-%b-%Y")

    return {
        "Timeframe": timeframe_label,
        "Signal": "🟢 Bullish" if pat_bias == "Bullish" else "🔴 Bearish",
        "Bias": pat_bias,
        "Pattern": pat_name,
        "Accuracy_%": accuracy_pct,
        "At_Level": f"{matched_level[0]} ({matched_level[1]}) [{matched_level[2]}]",
        "LTP": round(ltp, 2),
        "Next_Support": next_sup,
        "Next_Resistance": next_res,
        "Vol_x": vol_ratio,
        "Time": bar_time,
    }

    if avg_range is not None and avg_range > 0 and total_range < avg_range * 0.75:
        return None, None

    body = abs(cl1 - o1)
    prev_body = abs(cl0 - o0)
    upper_wick = h1 - max(o1, cl1)
    lower_wick = min(o1, cl1) - l1
    body_ratio = body / total_range
    close_pos = (cl1 - l1) / total_range

    if (
        (cl0 < o0)
        and (cl1 > o1)
        and (o1 <= cl0)
        and (cl1 >= o0)
        and (body >= max(prev_body * 1.1, total_range * 0.55))
        and (close_pos >= 0.72)
    ):
        return "Bullish", "Bullish Engulfing"

    if (
        (body > 0)
        and (lower_wick >= max(body * 2.2, total_range * 0.55))
        and (upper_wick <= total_range * 0.15)
        and (close_pos >= 0.75)
    ):
        return "Bullish", "Hammer / Pin Bar"

    if (cl1 > o1) and (body_ratio >= 0.78) and (close_pos >= 0.85):
        return "Bullish", "Bullish Marubozu"

    if (
        (cl0 > o0)
        and (cl1 < o1)
        and (o1 >= cl0)
        and (cl1 <= o0)
        and (body >= max(prev_body * 1.1, total_range * 0.55))
        and (close_pos <= 0.28)
    ):
        return "Bearish", "Bearish Engulfing"

    if (
        (body > 0)
        and (upper_wick >= max(body * 2.2, total_range * 0.55))
        and (lower_wick <= total_range * 0.15)
        and (close_pos <= 0.25)
    ):
        return "Bearish", "Shooting Star / Inverted Pin"

    if (cl1 < o1) and (body_ratio >= 0.78) and (close_pos <= 0.15):
        return "Bearish", "Bearish Marubozu"

    return None, None


def detect_index_level_events(
    fyers,
    index_label,
    index_symbol,
    oi_summary=None,
    lookback_days=5,
    tol_pct=0.12,
    round_step=100,
):
    df_d = get_candles(fyers, index_symbol, "D", 20)
    df_5m_raw = get_candles(fyers, index_symbol, "5", 5)
    df_5m = get_closed_5m_df(df_5m_raw)

    if df_d.empty or df_5m.empty or len(df_5m) < 12:
        return []

    last_5m_date = df_5m["datetime"].dt.date.iloc[-1]
    prev_daily = df_d[df_d["datetime"].dt.date < last_5m_date].tail(lookback_days)
    if prev_daily.empty:
        prev_daily = df_d.iloc[:-1].tail(lookback_days)

    levels = []

    for _, row in prev_daily.iterrows():
        d_str = row["datetime"].strftime("%d-%b")
        levels.append((f"{d_str} High", round(float(row["high"]), 2)))
        levels.append((f"{d_str} Low", round(float(row["low"]), 2)))
        levels.append((f"{d_str} Close", round(float(row["close"]), 2)))
        levels.append((f"{d_str} Open", round(float(row["open"]), 2)))

    if not prev_daily.empty:
        y_row = prev_daily.iloc[-1]
        yh, yl, yc = float(y_row["high"]), float(y_row["low"]), float(y_row["close"])
        pp = (yh + yl + yc) / 3.0
        r1 = 2 * pp - yl
        s1 = 2 * pp - yh
        r2 = pp + (yh - yl)
        s2 = pp - (yh - yl)
        levels.extend([
            ("Major Pivot (PP)", round(pp, 2)),
            ("Major Resistance R1", round(r1, 2)),
            ("Major Support S1", round(s1, 2)),
            ("Major Resistance R2", round(r2, 2)),
            ("Major Support S2", round(s2, 2)),
        ])

    if oi_summary:
        if oi_summary.get("resistance_1"):
            levels.append(("Major OI Resistance 1", round(float(oi_summary["resistance_1"]), 2)))
        if oi_summary.get("support_1"):
            levels.append(("Major OI Support 1", round(float(oi_summary["support_1"]), 2)))

    c_prev = df_5m.iloc[-2]
    c_cur = df_5m.iloc[-1]
    recent_ranges = (df_5m["high"].iloc[-11:-1] - df_5m["low"].iloc[-11:-1]).mean()

    cur_open = float(c_cur["open"])
    cur_high = float(c_cur["high"])
    cur_low = float(c_cur["low"])
    cur_close = float(c_cur["close"])
    prev_close = float(c_prev["close"])
    bar_time = c_cur["datetime"].strftime("%d-%b %H:%M")

    nearest_round = round(cur_close / round_step) * round_step
    for step_mult in (-1, 0, 1):
        rlvl = float(nearest_round + step_mult * round_step)
        if rlvl > 0:
            levels.append((f"Major Round Level ({int(rlvl)})", rlvl))

    pat_bias, pat_name = detect_candle_pattern_on_bar(c_prev, c_cur, avg_range=recent_ranges)

    dedup_levels = []
    seen_vals = []
    for lbl, val in levels:
        if any(abs(val - sv) / max(sv, 1.0) * 100.0 <= 0.03 for sv in seen_vals):
            for idx_l, (old_lbl, old_val) in enumerate(dedup_levels):
                if abs(val - old_val) / max(old_val, 1.0) * 100.0 <= 0.03:
                    if lbl not in old_lbl:
                        dedup_levels[idx_l] = (f"{old_lbl} / {lbl}", old_val)
                    break
        else:
            seen_vals.append(val)
            dedup_levels.append((lbl, val))

    events = []
    for lbl, lvl in dedup_levels:
        if lvl <= 0:
            continue
        tol_pts = lvl * (tol_pct / 100.0)

        is_breakout = (prev_close <= lvl) and (cur_close > lvl + tol_pts * 0.25) and (cur_close > cur_open)
        is_breakdown = (prev_close >= lvl) and (cur_close < lvl - tol_pts * 0.25) and (cur_close < cur_open)
        is_support = (abs(cur_low - lvl) <= tol_pts) and (cur_close > lvl) and (cur_close > cur_open)
        is_resistance = (abs(cur_high - lvl) <= tol_pts) and (cur_close < lvl) and (cur_close < cur_open)

        at_level = (abs(cur_low - lvl) <= tol_pts) or (abs(cur_high - lvl) <= tol_pts)
        has_pattern_at_level = at_level and (pat_name is not None)

        action_tags = []
        signal_dir = None

        if is_breakout:
            action_tags.append("🚀 Level Breakout")
            signal_dir = "🟢 Bullish"
        if is_breakdown:
            action_tags.append("🔻 Level Breakdown")
            signal_dir = "🔴 Bearish"
        if is_support and not is_breakout:
            action_tags.append("🛡️ Support Hold / Bounce")
            signal_dir = "🟢 Bullish"
        if is_resistance and not is_breakdown:
            action_tags.append("🧱 Resistance Rejection")
            signal_dir = "🔴 Bearish"
        if has_pattern_at_level:
            if (signal_dir == "🟢 Bullish" and pat_bias == "Bullish") or (signal_dir == "🔴 Bearish" and pat_bias == "Bearish") or (signal_dir is None):
                action_tags.append(f"🕯️ {pat_name}")
                if signal_dir is None:
                    signal_dir = "🟢 Bullish" if pat_bias == "Bullish" else "🔴 Bearish"

        if action_tags and signal_dir:
            events.append({
                "Index": index_label,
                "Signal": signal_dir,
                "Time": bar_time,
                "Spot_Close": round(cur_close, 2),
                "Level_Name": lbl,
                "Level_Price": lvl,
                "Action_&_Pattern": " + ".join(action_tags),
            })

    return events


def fetch_index_oi_sr(fyers, index_symbol, strike_count=12):
    try:
        res = fyers.optionchain(data={"symbol": index_symbol, "strikecount": strike_count, "timestamp": ""})
        if res.get("s") != "ok" or "data" not in res:
            return None, f"API Error: {res.get('message', res)}"

        oc_data = res["data"]
        options_chain = oc_data.get("optionsChain", [])
        if not options_chain:
            return None, "Option chain data उपलब्ध नाही."

        spot_ltp = None
        strikes_map = {}

        for row in options_chain:
            opt_type = str(row.get("option_type", "")).upper()
            strike = row.get("strike_price")
            if opt_type == "" or strike in (-1, 0, None):
                if row.get("ltp"):
                    spot_ltp = float(row["ltp"])
                continue

            strike = float(strike)
            if strike not in strikes_map:
                strikes_map[strike] = {
                    "Strike": strike,
                    "CE_OI": 0,
                    "CE_Chg_OI": 0,
                    "CE_LTP": 0.0,
                    "PE_OI": 0,
                    "PE_Chg_OI": 0,
                    "PE_LTP": 0.0,
                }

            oi_val = int(row.get("oi", 0) or 0)
            oich_val = int(row.get("oich", 0) or 0)
            ltp_val = float(row.get("ltp", 0.0) or 0.0)

            if opt_type == "CE":
                strikes_map[strike]["CE_OI"] = oi_val
                strikes_map[strike]["CE_Chg_OI"] = oich_val
                strikes_map[strike]["CE_LTP"] = ltp_val
            elif opt_type == "PE":
                strikes_map[strike]["PE_OI"] = oi_val
                strikes_map[strike]["PE_Chg_OI"] = oich_val
                strikes_map[strike]["PE_LTP"] = ltp_val

        if not strikes_map:
            return None, "Strike data रिकामा आहे."

        df_oc = pd.DataFrame(sorted(strikes_map.values(), key=lambda x: x["Strike"]))
        if spot_ltp is None:
            spot_ltp = float(df_oc["Strike"].median())

        ce_pos = df_oc[df_oc["CE_Chg_OI"] > 0]
        if not ce_pos.empty:
            res_row = ce_pos.loc[ce_pos["CE_Chg_OI"].idxmax()]
            res2_df = ce_pos.sort_values("CE_Chg_OI", ascending=False)
            res2_strike = res2_df.iloc[1]["Strike"] if len(res2_df) > 1 else res_row["Strike"]
        else:
            res_row = df_oc.loc[df_oc["CE_OI"].idxmax()]
            res2_strike = res_row["Strike"]

        pe_pos = df_oc[df_oc["PE_Chg_OI"] > 0]
        if not pe_pos.empty:
            sup_row = pe_pos.loc[pe_pos["PE_Chg_OI"].idxmax()]
            sup2_df = pe_pos.sort_values("PE_Chg_OI", ascending=False)
            sup2_strike = sup2_df.iloc[1]["Strike"] if len(sup2_df) > 1 else sup_row["Strike"]
        else:
            sup_row = df_oc.loc[df_oc["PE_OI"].idxmax()]
            sup2_strike = sup_row["Strike"]

        total_ce_chg = int(df_oc["CE_Chg_OI"].sum())
        total_pe_chg = int(df_oc["PE_Chg_OI"].sum())
        pcr_chg = round(total_pe_chg / total_ce_chg, 2) if total_ce_chg != 0 else 0.0

        if total_pe_chg > total_ce_chg * 1.15:
            oi_trend = "🟢 Bullish (Put Writing जास्त)"
        elif total_ce_chg > total_pe_chg * 1.15:
            oi_trend = "🔴 Bearish (Call Writing जास्त)"
        else:
            oi_trend = "🟡 Sideways / Range-Bound"

        summary = {
            "spot": round(spot_ltp, 2),
            "resistance_1": res_row["Strike"],
            "res1_chg_oi": int(res_row["CE_Chg_OI"]),
            "resistance_2": res2_strike,
            "support_1": sup_row["Strike"],
            "sup1_chg_oi": int(sup_row["PE_Chg_OI"]),
            "support_2": sup2_strike,
            "total_ce_chg": total_ce_chg,
            "total_pe_chg": total_pe_chg,
            "pcr_chg": pcr_chg,
            "trend": oi_trend,
            "df_oc": df_oc,
        }
        return summary, None
    except Exception as e:
        return None, str(e)


def analyze_sectorial_institutional_flow(fyers, sector_cfg, universe_list):
    sec_name = sector_cfg["name"]
    sec_sym = sector_cfg["symbol"]

    df_d = get_candles(fyers, sec_sym, "D", 15)
    df_15m = get_candles(fyers, sec_sym, "15", 5)
    df_5m = get_candles(fyers, sec_sym, "5", 5)

    if df_15m.empty or df_5m.empty:
        return None

    last_date = df_5m["datetime"].dt.date.iloc[-1]
    day_15m = df_15m[df_15m["datetime"].dt.date == last_date].reset_index(drop=True)
    day_5m = df_5m[df_5m["datetime"].dt.date == last_date].reset_index(drop=True)

    if day_15m.empty or day_5m.empty:
        return None

    prev_close = None
    if not df_d.empty:
        prev_d = df_d[df_d["datetime"].dt.date < last_date]
        if not prev_d.empty:
            prev_close = float(prev_d["close"].iloc[-1])
    if prev_close is None or prev_close <= 0:
        prev_close = float(day_15m["open"].iloc[0])

    first_15 = day_15m.iloc[0]
    f15_high = float(first_15["high"])
    f15_low = float(first_15["low"])
    f15_close = float(first_15["close"])

    cur_spot = float(day_5m["close"].iloc[-1])
    day_high = float(day_5m["high"].max())
    day_low = float(day_5m["low"].min())
    day_range = day_high - day_low

    post_15m_pct = ((cur_spot - f15_close) / f15_close) * 100.0 if f15_close > 0 else 0.0
    overall_chg_pct = ((cur_spot - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

    after_930_5m = day_5m[day_5m["datetime"].dt.strftime("%H:%M") >= "09:30"]
    total_post_bars = max(len(after_930_5m), 1)
    above_15h_bars = int((after_930_5m["close"] > f15_high).sum()) if not after_930_5m.empty else 0
    below_15l_bars = int((after_930_5m["close"] < f15_low).sum()) if not after_930_5m.empty else 0

    close_pos_in_day = ((cur_spot - day_low) / day_range) if day_range > 0 else 0.5

    reasons = []
    if cur_spot > f15_high and post_15m_pct > 0:
        flow_direction = "🟢 Heavy Buying (Inflow)"
        sustained_ratio = (above_15h_bars / total_post_bars) * 100.0
        flow_score = (post_15m_pct * 25.0) + (max(overall_chg_pct, 0) * 15.0) + (sustained_ratio * 0.35) + (close_pos_in_day * 20.0)
        reasons.append(f"15m High ({round(f15_high, 1)}) ब्रेकआउट")
        reasons.append(f"9:30 नंतर +{round(post_15m_pct, 2)}%")
        reasons.append(f"{above_15h_bars}/{total_post_bars} कॅन्डल्स वर टिकल्या")
    elif cur_spot < f15_low and post_15m_pct < 0:
        flow_direction = "🔴 Heavy Selling (Outflow)"
        sustained_ratio = (below_15l_bars / total_post_bars) * 100.0
        flow_score = (abs(post_15m_pct) * 25.0) + (abs(min(overall_chg_pct, 0)) * 15.0) + (sustained_ratio * 0.35) + ((1.0 - close_pos_in_day) * 20.0)
        reasons.append(f"15m Low ({round(f15_low, 1)}) ब्रेकडाऊन")
        reasons.append(f"9:30 नंतर {round(post_15m_pct, 2)}%")
        reasons.append(f"{below_15l_bars}/{total_post_bars} कॅन्डल्स खाली टिकल्या")
    else:
        flow_direction = "🟡 Sideways / Mixed"
        flow_score = abs(post_15m_pct) * 10.0
        reasons.append("पहिल्या 15m रेंजमध्येच व्यवहार")

    return {
        "Sector": sec_name,
        "Symbol": sec_sym,
        "Flow_Status": flow_direction,
        "Money_Flow_Score": round(flow_score, 1),
        "Spot": round(cur_spot, 2),
        "Day_Chg_%": round(overall_chg_pct, 2),
        "Post_930_Chg_%": round(post_15m_pct, 2),
        "First_15m_High": round(f15_high, 2),
        "First_15m_Low": round(f15_low, 2),
        "Detail": " | ".join(reasons),
        "leaders": sector_cfg["leaders"],
        "keywords": sector_cfg["keywords"],
    }


def scan_strong_stocks_in_sector(fyers, sector_info, universe_list, flow_bias="Bullish"):
    leader_set = set(sector_info.get("leaders", []))
    keywords = [k.lower() for k in sector_info.get("keywords", [])]

    candidate_stocks = []
    seen = set()
    for f_sym, sname, sec, src_tag in universe_list:
        if sname in seen:
            continue
        sec_low = str(sec).lower()
        if (sname in leader_set) or any(kw in sec_low for kw in keywords):
            seen.add(sname)
            candidate_stocks.append((f_sym, sname, sec, src_tag))

    for l_sym in sector_info.get("leaders", []):
        if l_sym not in seen:
            seen.add(l_sym)
            candidate_stocks.append((f"NSE:{l_sym}-EQ", l_sym, sector_info["Sector"], "Sector Leader"))

    strong_rows = []
    for f_sym, sname, sec, src_tag in candidate_stocks:
        try:
            df_d = get_candles(fyers, f_sym, "D", 30)
            df_15m = get_candles(fyers, f_sym, "15", 5)
            df_5m = get_candles(fyers, f_sym, "5", 5)
            if df_d.empty or df_15m.empty or df_5m.empty:
                continue

            last_date = df_5m["datetime"].dt.date.iloc[-1]
            day_15m = df_15m[df_15m["datetime"].dt.date == last_date].reset_index(drop=True)
            day_5m = df_5m[df_5m["datetime"].dt.date == last_date].reset_index(drop=True)
            if day_15m.empty or day_5m.empty:
                continue

            prev_d = df_d[df_d["datetime"].dt.date < last_date]
            if prev_d.empty:
                continue

            prev_close = float(prev_d["close"].iloc[-1])
            avg_daily_vol = float(prev_d["volume"].tail(20).mean())
            if prev_close <= 0:
                continue

            f15_high = float(day_15m["high"].iloc[0])
            f15_low = float(day_15m["low"].iloc[0])
            f15_close = float(day_15m["close"].iloc[0])

            ltp = float(day_5m["close"].iloc[-1])
            day_high = float(day_5m["high"].max())
            day_low = float(day_5m["low"].min())
            day_range = day_high - day_low

            tp = (day_5m["high"] + day_5m["low"] + day_5m["close"]) / 3.0
            cum_vol = day_5m["volume"].sum()
            vwap_val = float((tp * day_5m["volume"]).sum() / cum_vol) if cum_vol > 0 else ltp

            bars_elapsed = max(len(day_5m), 1)
            day_fraction = min(max(bars_elapsed / 75.0, 0.15), 1.0)
            expected_vol = avg_daily_vol * day_fraction
            vol_pace_x = round(float(cum_vol) / expected_vol, 2) if expected_vol > 0 else 1.0

            post_15_chg_pct = ((ltp - f15_close) / f15_close) * 100.0 if f15_close > 0 else 0.0
            day_chg_pct = ((ltp - prev_close) / prev_close) * 100.0
            turnover_cr = round((ltp * float(cum_vol)) / 1_00_00_000, 2)
            close_pos = ((ltp - day_low) / day_range) if day_range > 0 else 0.5

            tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(sname)}"

            if flow_bias == "Bullish":
                if day_chg_pct >= 0.8 and ltp > f15_high and ltp >= vwap_val and close_pos >= 0.60:
                    strength_score = round((day_chg_pct * 12.0) + (post_15_chg_pct * 15.0) + (vol_pace_x * 18.0) + (close_pos * 20.0), 1)
                    strong_rows.append({
                        "Strength_Score": strength_score,
                        "Stock": sname,
                        "Group": src_tag,
                        "LTP": round(ltp, 2),
                        "Day_Chg_%": round(day_chg_pct, 2),
                        "Post_930_%": round(post_15_chg_pct, 2),
                        "15m_High": round(f15_high, 2),
                        "VWAP": round(vwap_val, 2),
                        "Vol_Pace_x": vol_pace_x,
                        "Turnover_Cr": turnover_cr,
                        "Setup": f"Above 15m High & VWAP | Vol {vol_pace_x}x",
                        "Chart": tv_url,
                    })
            else:
                if day_chg_pct <= -0.8 and ltp < f15_low and ltp <= vwap_val and close_pos <= 0.40:
                    strength_score = round((abs(day_chg_pct) * 12.0) + (abs(post_15_chg_pct) * 15.0) + (vol_pace_x * 18.0) + ((1.0 - close_pos) * 20.0), 1)
                    strong_rows.append({
                        "Strength_Score": strength_score,
                        "Stock": sname,
                        "Group": src_tag,
                        "LTP": round(ltp, 2),
                        "Day_Chg_%": round(day_chg_pct, 2),
                        "Post_930_%": round(post_15_chg_pct, 2),
                        "15m_Low": round(f15_low, 2),
                        "VWAP": round(vwap_val, 2),
                        "Vol_Pace_x": vol_pace_x,
                        "Turnover_Cr": turnover_cr,
                        "Setup": f"Below 15m Low & VWAP | Vol {vol_pace_x}x",
                        "Chart": tv_url,
                    })
        except Exception:
            pass

    if strong_rows:
        df_s = pd.DataFrame(strong_rows).sort_values("Strength_Score", ascending=False).reset_index(drop=True)
        return df_s
    return pd.DataFrame()


def detect_smart_money_intraday_pre_move(
    df_daily,
    df_5m,
    max_open_gap_pct=1.0,
    max_already_moved_pct=2.0,
    min_vol_mult=1.2,
    squeeze_pct=1.4,
    min_rsi_5m=50.0,
):
    if df_daily is None or df_daily.empty or len(df_daily) < 5 or df_5m is None or df_5m.empty or len(df_5m) < 8:
        return None

    df_calc = df_5m.copy()
    df_calc["RSI_5m"] = compute_rsi(df_calc["close"], 14)
    df_calc["EMA_9"] = df_calc["close"].ewm(span=9, adjust=False).mean()
    df_calc["EMA_20"] = df_calc["close"].ewm(span=20, adjust=False).mean()

    last_date = df_calc["datetime"].dt.date.iloc[-1]
    prev_d = df_daily[df_daily["datetime"].dt.date < last_date]
    if prev_d.empty:
        prev_d = df_daily.iloc[:-1]
    if prev_d.empty:
        return None

    prev_close = float(prev_d["close"].iloc[-1])
    prev_high = float(prev_d["high"].iloc[-1])
    prev_low = float(prev_d["low"].iloc[-1])
    if prev_close <= 0:
        return None

    day_df = df_calc[df_calc["datetime"].dt.date == last_date].reset_index(drop=True)
    if day_df.empty:
        return None

    today_open = float(day_df["open"].iloc[0])
    open_gap_pct = ((today_open - prev_close) / prev_close) * 100.0
    if abs(open_gap_pct) > max_open_gap_pct:
        return None

    cur = day_df.iloc[-1]
    c_close = float(cur["close"])
    c_open = float(cur["open"])
    c_high = float(cur["high"])
    c_low = float(cur["low"])

    current_move_pct = ((c_close - prev_close) / prev_close) * 100.0
    if abs(current_move_pct) > max_already_moved_pct:
        return None

    typical_price = (day_df["high"] + day_df["low"] + day_df["close"]) / 3.0
    cum_pv = (typical_price * day_df["volume"]).cumsum()
    cum_vol = day_df["volume"].cumsum().replace(0, float("nan"))
    day_df["VWAP"] = (cum_pv / cum_vol).fillna(day_df["close"])
    vwap_now = float(day_df["VWAP"].iloc[-1])
    ema9_now = float(cur["EMA_9"])
    rsi_now = float(cur["RSI_5m"])

    hist_window = df_calc.iloc[-12:-1]
    avg_vol = float(hist_window["volume"].mean()) if not hist_window.empty else 0.0
    cur_vol = float(cur["volume"])
    vol_ratio = round(cur_vol / avg_vol, 2) if avg_vol > 0 else 1.0

    recent_bars = day_df.iloc[-6:] if len(day_df) >= 6 else day_df
    cons_high = float(recent_bars["high"].max())
    cons_low = float(recent_bars["low"].min())
    cons_range_pct = ((cons_high - cons_low) / cons_low) * 100.0 if cons_low > 0 else 999.0

    day_low_so_far = float(day_df["low"].min())
    day_high_so_far = float(day_df["high"].max())
    lower_wick = min(c_open, c_close) - c_low
    upper_wick = c_high - max(c_open, c_close)
    bar_body = abs(c_close - c_open)

    bull_liq_sweep = (
        (day_low_so_far < prev_low or lower_wick > max(bar_body * 1.1, c_close * 0.001))
        and (c_close >= vwap_now)
    )
    bear_liq_sweep = (
        (day_high_so_far > prev_high or upper_wick > max(bar_body * 1.1, c_close * 0.001))
        and (c_close <= vwap_now)
    )

    bull_fvg = False
    bear_fvg = False
    if len(day_df) >= 3:
        b0, b1, b2 = day_df.iloc[-3], day_df.iloc[-2], day_df.iloc[-1]
        if float(b2["low"]) > float(b0["high"]) and float(b1["close"]) > float(b1["open"]):
            bull_fvg = True
        if float(b2["high"]) < float(b0["low"]) and float(b1["close"]) < float(b1["open"]):
            bear_fvg = True

    is_tight_base = cons_range_pct <= squeeze_pct
    has_sm_vol = vol_ratio >= min_vol_mult

    if (
        (c_close >= vwap_now)
        and (c_close >= ema9_now * 0.997)
        and (rsi_now >= min_rsi_5m)
        and (has_sm_vol or bull_liq_sweep or bull_fvg or is_tight_base)
    ):
        smc_tags = []
        if bull_liq_sweep:
            smc_tags.append("SMC Liquidity Sweep")
        if bull_fvg:
            smc_tags.append("Bullish FVG")
        if is_tight_base:
            smc_tags.append(f"Tight Base ({round(cons_range_pct, 2)}%)")
        if not smc_tags:
            smc_tags.append("VWAP/OB Accumulation")
        return {
            "Trade_Type": "⚡ Intraday",
            "Signal": "🟢 SMC Bullish Ready",
            "Time": cur["datetime"].strftime("%H:%M"),
            "Open_Gap_%": round(open_gap_pct, 2),
            "Now_Chg_%": round(current_move_pct, 2),
            "LTP": round(c_close, 2),
            "VWAP": round(vwap_now, 2),
            "5m_Vol_x": vol_ratio,
            "Range_%": round(cons_range_pct, 2),
            "Setup": f"Open {round(open_gap_pct, 2)}% | Now {round(current_move_pct, 2)}% | {' + '.join(smc_tags)} | Vol {vol_ratio}x",
        }

    if (
        (c_close <= vwap_now)
        and (c_close <= ema9_now * 1.003)
        and (rsi_now <= (100.0 - min_rsi_5m))
        and (has_sm_vol or bear_liq_sweep or bear_fvg or is_tight_base)
    ):
        smc_tags = []
        if bear_liq_sweep:
            smc_tags.append("SMC Liquidity Sweep")
        if bear_fvg:
            smc_tags.append("Bearish FVG")
        if is_tight_base:
            smc_tags.append(f"Tight Base ({round(cons_range_pct, 2)}%)")
        if not smc_tags:
            smc_tags.append("VWAP/OB Distribution")
        return {
            "Trade_Type": "⚡ Intraday",
            "Signal": "🔴 SMC Bearish Ready",
            "Time": cur["datetime"].strftime("%H:%M"),
            "Open_Gap_%": round(open_gap_pct, 2),
            "Now_Chg_%": round(current_move_pct, 2),
            "LTP": round(c_close, 2),
            "VWAP": round(vwap_now, 2),
            "5m_Vol_x": vol_ratio,
            "Range_%": round(cons_range_pct, 2),
            "Setup": f"Open {round(open_gap_pct, 2)}% | Now {round(current_move_pct, 2)}% | {' + '.join(smc_tags)} | Vol {vol_ratio}x",
        }

    return None


def detect_swing_bullish_pattern_and_pullback(
    df_daily,
    min_vol_ratio=0.8,
    pullback_ema_tol=0.025,
    max_today_runup_pct=5.5,
):
    if df_daily is None or df_daily.empty or len(df_daily) < 25:
        return None

    df = df_daily.copy()
    df["EMA_10"] = df["close"].ewm(span=10, adjust=False).mean()
    df["EMA_20"] = df["close"].ewm(span=20, adjust=False).mean()
    df["EMA_50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["EMA_200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["VOL_SMA_20"] = df["volume"].rolling(20).mean()
    df["RSI_14"] = compute_rsi(df["close"], 14)

    c_p2 = df.iloc[-3]
    c_p1 = df.iloc[-2]
    c_today = df.iloc[-1]

    o_p2, h_p2, l_p2, cl_p2 = float(c_p2["open"]), float(c_p2["high"]), float(c_p2["low"]), float(c_p2["close"])
    o_p1, h_p1, l_p1, cl_p1 = float(c_p1["open"]), float(c_p1["high"]), float(c_p1["low"]), float(c_p1["close"])
    o_td, h_td, l_td, cl_td = float(c_today["open"]), float(c_today["high"]), float(c_today["low"]), float(c_today["close"])

    if cl_p1 <= 0 or cl_td <= 0:
        return None

    today_chg_pct = ((cl_td - cl_p1) / cl_p1) * 100.0
    if today_chg_pct > max_today_runup_pct:
        return None

    vol_sma20 = float(c_today["VOL_SMA_20"]) if pd.notna(c_today["VOL_SMA_20"]) else 0.0
    vol_today = float(c_today["volume"])
    vol_ratio = round(vol_today / vol_sma20, 2) if vol_sma20 > 0 else 1.0
    if vol_ratio < min_vol_ratio:
        return None

    rng_p1 = h_p1 - l_p1
    body_p1 = abs(cl_p1 - o_p1)
    lower_wick_p1 = min(o_p1, cl_p1) - l_p1
    upper_wick_p1 = h_p1 - max(o_p1, cl_p1)
    mid_p2 = (o_p2 + cl_p2) / 2.0

    patterns_found = []
    if rng_p1 > 0:
        if (lower_wick_p1 >= max(body_p1 * 1.4, rng_p1 * 0.42)) and (upper_wick_p1 <= rng_p1 * 0.32) and (cl_p1 >= l_p1 + rng_p1 * 0.50):
            patterns_found.append("Hammer / Dragonfly")
        if (upper_wick_p1 >= max(body_p1 * 1.4, rng_p1 * 0.42)) and (lower_wick_p1 <= rng_p1 * 0.28):
            patterns_found.append("Inverted Hammer")
        if (cl_p2 < o_p2) and (cl_p1 > o_p1) and (o_p1 <= cl_p2 * 1.003) and (cl_p1 >= o_p2 * 0.997):
            patterns_found.append("Bullish Engulfing")
        if (cl_p2 < o_p2) and (cl_p1 > o_p1) and (o_p1 <= l_p2 * 1.003) and (cl_p1 >= mid_p2):
            patterns_found.append("Piercing Line")
        if (cl_p2 < o_p2) and (cl_p1 > o_p1) and (o_p1 >= cl_p2) and (cl_p1 <= o_p2):
            patterns_found.append("Bullish Harami")
        if (cl_p2 < o_p2) and (cl_p1 >= o_p1) and (abs(l_p1 - l_p2) / max(l_p1, 1.0) <= 0.005):
            patterns_found.append("Tweezer Bottom")
        if len(df) >= 4:
            c_p3 = df.iloc[-4]
            o_p3, cl_p3 = float(c_p3["open"]), float(c_p3["close"])
            if (cl_p3 < o_p3) and (abs(cl_p2 - o_p2) <= abs(cl_p3 - o_p3) * 0.55) and (cl_p1 > o_p1) and (cl_p1 > (o_p3 + cl_p3) / 2.0):
                patterns_found.append("Morning Star")
        if (cl_p1 > o_p1) and (body_p1 / rng_p1 >= 0.58):
            patterns_found.append("Bullish Marubozu / Thrust")

    closed_above_pattern_high = (cl_td > h_p1) and (cl_td >= o_td)
    pattern_high_confirm = bool(patterns_found) and closed_above_pattern_high

    ema20 = float(c_today["EMA_20"])
    ema50 = float(c_today["EMA_50"])
    ema200 = float(c_today["EMA_200"])
    rsi_now = float(c_today["RSI_14"])

    recent_low_3d = min(float(c_p2["low"]), l_p1, l_td)
    lookback_slice = df["high"].iloc[-16:-2] if len(df) >= 16 else df["high"].iloc[:-1]
    recent_high_15d = float(lookback_slice.max()) if not lookback_slice.empty else h_p1
    pullback_depth_pct = ((recent_high_15d - recent_low_3d) / recent_high_15d) * 100.0 if recent_high_15d > 0 else 0.0

    near_ema20 = abs(recent_low_3d - ema20) / max(ema20, 1.0) <= pullback_ema_tol and cl_td > ema20
    near_ema50 = abs(recent_low_3d - ema50) / max(ema50, 1.0) <= pullback_ema_tol and cl_td > ema50
    near_ema200 = (len(df) >= 150) and (abs(recent_low_3d - ema200) / max(ema200, 1.0) <= pullback_ema_tol) and (cl_td > ema200)

    is_pullback_bounce = (
        (1.2 <= pullback_depth_pct <= 15.0)
        and (near_ema20 or near_ema50 or near_ema200)
        and (cl_td > o_td)
        and (cl_td > cl_p1)
        and (35.0 <= rsi_now <= 72.0)
    )

    if not (pattern_high_confirm or is_pullback_bounce):
        return None

    setup_parts = []
    if pattern_high_confirm:
        setup_parts.append(f"1D {patterns_found[0]} High ({round(h_p1, 2)}) वर Close")
    if is_pullback_bounce:
        ema_lbl = "200 EMA" if near_ema200 else ("50 EMA" if near_ema50 else "20 EMA")
        setup_parts.append(f"Pullback ({round(pullback_depth_pct, 1)}%) @ {ema_lbl}")

    return {
        "Trade_Type": "📈 Swing Trade",
        "Signal": "🟢 Swing Bullish",
        "Close": round(cl_td, 2),
        "Pattern_High": round(h_p1, 2),
        "Day_Chg_%": round(today_chg_pct, 2),
        "1D_Pattern": patterns_found[0] if patterns_found else "Pullback Reversal",
        "Pullback_Status": f"Yes ({round(pullback_depth_pct, 1)}%)" if is_pullback_bounce else "Pattern High Breakout",
        "RSI_1D": round(rsi_now, 1),
        "Vol_x": vol_ratio,
        "Setup": " | ".join(setup_parts) + f" | Vol {vol_ratio}x",
    }


def evaluate_nifty500_stock(
    symbol,
    df,
    min_price=50.0,
    max_price=50000.0,
    min_vol_ratio=1.0,
    min_turnover=5_00_00_000,
    support_tol=0.02,
):
    if df is None or df.empty or len(df) < 55:
        return None

    df = df.copy()
    df["EMA_10"] = df["close"].ewm(span=10, adjust=False).mean()
    df["EMA_30"] = df["close"].ewm(span=30, adjust=False).mean()
    df["EMA_50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["EMA_200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["VOL_SMA_20"] = df["volume"].rolling(20).mean()
    df["RSI_14"] = compute_rsi(df["close"], 14)

    c_prev2 = df.iloc[-3]
    c_yest = df.iloc[-2]
    c_today = df.iloc[-1]

    close_today = float(c_today["close"])
    vol_today = float(c_today["volume"])
    turnover = close_today * vol_today

    if not (min_price <= close_today <= max_price):
        return None
    if turnover < min_turnover:
        return None

    y_low = float(c_yest["low"])
    y_close = float(c_yest["close"])
    y_open = float(c_yest["open"])
    y_high = float(c_yest["high"])
    ema50_y = float(c_yest["EMA_50"])
    ema200_y = float(c_yest["EMA_200"])

    near_50 = abs(y_low - ema50_y) / ema50_y <= support_tol and y_close >= ema50_y * (1 - support_tol * 0.5)
    near_200 = (len(df) >= 150) and (abs(y_low - ema200_y) / ema200_y <= support_tol) and (y_close >= ema200_y * (1 - support_tol * 0.5))

    if not (near_50 or near_200):
        return None
    support_used = "200 EMA" if near_200 else "50 EMA"

    if not (y_close > y_open):
        return None

    y_range = y_high - y_low
    if y_range <= 0:
        return None
    y_body = y_close - y_open
    y_lower_wick = y_open - y_low
    y_upper_wick = y_high - y_close

    is_hammer = (y_lower_wick >= y_body * 1.8) and (y_upper_wick <= y_body * 0.5)
    is_engulfing = (
        (float(c_prev2["close"]) < float(c_prev2["open"]))
        and (y_open <= float(c_prev2["close"]))
        and (y_close >= float(c_prev2["open"]))
    )

    if not (is_hammer or is_engulfing):
        return None
    pattern_matched = "Bullish Engulfing" if is_engulfing else "Hammer"

    if not (close_today > y_high):
        return None

    vol_sma20 = float(c_today["VOL_SMA_20"]) if pd.notna(c_today["VOL_SMA_20"]) else 0.0
    if vol_sma20 <= 0 or vol_today <= vol_sma20:
        return None
    vol_ratio = round(vol_today / vol_sma20, 2)
    if vol_ratio < min_vol_ratio:
        return None

    rsi_yest = float(c_yest["RSI_14"])
    rsi_today = float(c_today["RSI_14"])
    ema10_today = float(c_today["EMA_10"])
    ema30_today = float(c_today["EMA_30"])

    if not (30.0 <= rsi_yest <= 48.0):
        return None
    if not (rsi_today > rsi_yest):
        return None
    if not (ema10_today > ema30_today):
        return None

    short_sym = symbol.replace("NSE:", "").replace("-EQ", "")
    news_items = fetch_stock_news(short_sym, days_window=7)
    news_sentiment = news_items[0]["sentiment"] if news_items else "⚪ Neutral"

    return {
        "Trade_Type": "📈 Swing Trade (5-Rule)",
        "Close": round(close_today, 2),
        "Prev_High": round(y_high, 2),
        "Support_EMA": support_used,
        "Yest_Pattern": pattern_matched,
        "RSI_Yest_to_Now": f"{round(rsi_yest, 1)} → {round(rsi_today, 1)}",
        "Vol_Spike_x": vol_ratio,
        "Turnover_Cr": round(turnover / 1_00_00_000, 2),
        "News Sentiment": news_sentiment,
        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_sym)}",
    }



# ==============================================================================
# MULTI-TIMEFRAME (MTF) 20 SMA + CANDLESTICK PATTERN SCANNER (API-QUOTA SAFE)
# ==============================================================================
def compute_rvol_mtf(df: pd.DataFrame, lookback: int = 20) -> float:
    if df is None or df.empty or "volume" not in df.columns or len(df) < lookback + 1:
        return 1.0
    avg_vol = float(df["volume"].iloc[-(lookback + 1):-1].mean())
    curr_vol = float(df["volume"].iloc[-1])
    if avg_vol <= 0:
        return 1.0
    return round(curr_vol / avg_vol, 2)


def is_false_pattern_mtf(df: pd.DataFrame, lookback: int = 20):
    """खोटे / कमकुवत कॅन्डल पॅटर्न फिल्टर करते."""
    if df is None or df.empty or len(df) < lookback + 1:
        return True, "Insufficient bars"

    o = float(df["open"].iloc[-1])
    h = float(df["high"].iloc[-1])
    l = float(df["low"].iloc[-1])
    c = float(df["close"].iloc[-1])

    rng = max(h - l, 1e-9)
    body = abs(c - o)
    avg_rng = float((df["high"] - df["low"]).iloc[-(lookback + 1):-1].mean())

    if avg_rng > 0 and rng < avg_rng * 0.45:
        return True, "Tiny range / low participation"
    if body / rng < 0.15:
        return True, "Doji / indecisive body"
    return False, "OK"


def detect_candle_signal_mtf(df: pd.DataFrame, direction: str = "BULLISH"):
    """20 SMA जवळ Engulfing किंवा Rejection Wick पॅटर्न तपासते."""
    if df is None or df.empty or len(df) < 22:
        return False, "No data"

    sma20 = df["close"].rolling(20).mean()
    o = float(df["open"].iloc[-1])
    h = float(df["high"].iloc[-1])
    l = float(df["low"].iloc[-1])
    c = float(df["close"].iloc[-1])
    po = float(df["open"].iloc[-2])
    pc = float(df["close"].iloc[-2])
    sma_last = float(sma20.iloc[-1])

    body = abs(c - o)
    lower_wick = min(o, c) - l
    upper_wick = h - max(o, c)

    if direction == "BULLISH":
        near_sma = abs(l - sma_last) / max(sma_last, 1e-9) <= 0.015 or (pc <= sma_last and c >= sma_last)
        engulfing = (c > o) and (pc < po) and (c >= po) and (o <= pc)
        hammer = (c > o) and (lower_wick >= body * 1.6) and (upper_wick <= body * 0.6)
        if near_sma and (engulfing or hammer):
            return True, "Bullish Engulfing" if engulfing else "Hammer Rejection"
        if c > sma_last:
            return False, "Above 20 SMA (no pattern)"
        return False, "Below 20 SMA"

    near_sma = abs(h - sma_last) / max(sma_last, 1e-9) <= 0.015 or (pc >= sma_last and c <= sma_last)
    engulfing = (c < o) and (pc > po) and (c <= po) and (o >= pc)
    shooting_star = (c < o) and (upper_wick >= body * 1.6) and (lower_wick <= body * 0.6)
    if near_sma and (engulfing or shooting_star):
        return True, "Bearish Engulfing" if engulfing else "Shooting Star Rejection"
    if c < sma_last:
        return False, "Below 20 SMA (no pattern)"
    return False, "Above 20 SMA"


def score_mtf_setup(
    df_1d: pd.DataFrame,
    df_15m: pd.DataFrame = None,
    df_5m: pd.DataFrame = None,
    mode: str = "INTRADAY_FNO",
    direction: str = "BULLISH",
) -> dict:
    """
    mode:
      - 'INTRADAY_FNO': 1D (35%) + 15m (35%) + 5m (30%)
      - 'SWING_N500'  : 1D (60%) + 15m (40%)  # API कॉल्स वाचवण्यासाठी 5m वगळले
    """
    weights = (
        {"1D": 35, "15m": 35, "5m": 30}
        if mode == "INTRADAY_FNO"
        else {"1D": 60, "15m": 40, "5m": 0}
    )
    frames = {"1D": df_1d, "15m": df_15m, "5m": df_5m}

    total_score = 0.0
    statuses = {}
    reasons = []
    blocked = False

    for tf, w in weights.items():
        if w == 0:
            statuses[tf] = "SKIPPED"
            continue
        df = frames.get(tf)
        bad, reason = is_false_pattern_mtf(df)
        if bad and tf in ("5m" if mode == "INTRADAY_FNO" else "1D"):
            blocked = True
            reasons.append(f"{tf}: {reason}")

        ok, label = detect_candle_signal_mtf(df, direction=direction)
        statuses[tf] = label
        if ok:
            total_score += w
            reasons.append(f"{tf} OK ({label})")
        elif df is not None and not df.empty and len(df) >= 20:
            sma20 = float(df["close"].rolling(20).mean().iloc[-1])
            c_last = float(df["close"].iloc[-1])
            trend_aligned = (c_last > sma20) if direction == "BULLISH" else (c_last < sma20)
            if trend_aligned:
                total_score += w * 0.55
                reasons.append(f"{tf} Trend Only")

    exec_df = df_5m if (mode == "INTRADAY_FNO" and df_5m is not None and not df_5m.empty) else df_1d
    rvol_exec = compute_rvol_mtf(exec_df)
    last_close = float(df_1d["close"].iloc[-1]) if df_1d is not None and not df_1d.empty else 0.0
    sl_ref = 0.0
    if exec_df is not None and not exec_df.empty:
        sl_ref = float(exec_df["low"].iloc[-1]) if direction == "BULLISH" else float(exec_df["high"].iloc[-1])

    verdict = "NO_TRADE" if blocked or total_score < 60 else ("A+ MTF" if total_score >= 80 else "WATCH")

    return {
        "Direction": direction,
        "MTF_Score": round(total_score, 1),
        "Verdict": verdict,
        "1D": statuses.get("1D", "-"),
        "15m": statuses.get("15m", "-"),
        "5m": statuses.get("5m", "-"),
        "RVOL": rvol_exec,
        "LTP": round(last_close, 2),
        "SL_Ref": round(sl_ref, 2),
        "Notes": " | ".join(reasons[:4]),
    }


def _fyers_resolution_mtf(tf: str) -> str:
    return {"5": "5", "15": "15", "D": "D", "1D": "D"}.get(str(tf), "15")


@st.cache_data(ttl=300, show_spinner=False)
def fetch_fyers_history_mtf_df(
    _fyers_client,
    symbol: str,
    resolution: str = "15",
    lookback_days: int = 5,
    range_tag: str = "",
) -> pd.DataFrame:
    """Fyers history() ला DataFrame मध्ये रूपांतरित करते (cache-safe)."""
    res = _fyers_resolution_mtf(resolution)
    return get_candles(_fyers_client, symbol, res, max(lookback_days, 2))


def make_fyers_mtf_fetcher(fyers_client):
    now_ist = datetime.now(IST)
    bucket_5m = now_ist.strftime("%Y%m%d_%H") + f"_{now_ist.minute // 5}"
    bucket_15m = now_ist.strftime("%Y%m%d_%H") + f"_{now_ist.minute // 15}"
    bucket_1d = now_ist.strftime("%Y%m%d")

    def _fetch(symbol: str, resolution: str, lookback_days: int) -> pd.DataFrame:
        res = _fyers_resolution_mtf(resolution)
        tag = bucket_1d if res == "D" else (bucket_15m if res == "15" else bucket_5m)
        return fetch_fyers_history_mtf_df(fyers_client, symbol, res, lookback_days, tag)

    return _fetch


def run_tiered_mtf_scan(
    symbols: list,
    fetch_history_fn,
    mode: str = "INTRADAY_FNO",
    pre_filter_cap: int = 12,
) -> pd.DataFrame:
    """Fyers quota वाचवण्यासाठी आधी 1D वरून टॉप स्टॉक्स निवडतो, मगच intraday frames मागवतो."""
    shortlist = []
    for sym in symbols:
        df_1d = fetch_history_fn(sym, "D", 60)
        if df_1d is None or df_1d.empty or len(df_1d) < 22:
            continue
        sma20 = float(df_1d["close"].rolling(20).mean().iloc[-1])
        c_last = float(df_1d["close"].iloc[-1])
        c_prev = float(df_1d["close"].iloc[-2])
        pct_move = abs(c_last - c_prev) / max(c_prev, 1e-9) * 100.0
        dist_sma = abs(c_last - sma20) / max(sma20, 1e-9) * 100.0
        shortlist.append((pct_move + (2.0 if dist_sma <= 1.5 else 0.0), sym, df_1d))

    shortlist.sort(key=lambda x: x[0], reverse=True)
    top_picks = shortlist[:pre_filter_cap]

    rows = []
    for _, sym, df_1d in top_picks:
        df_15m = fetch_history_fn(sym, "15", 5)
        df_5m = fetch_history_fn(sym, "5", 2) if mode == "INTRADAY_FNO" else None

        sma20_1d = float(df_1d["close"].rolling(20).mean().iloc[-1])
        direction = "BULLISH" if float(df_1d["close"].iloc[-1]) >= sma20_1d else "BEARISH"

        res = score_mtf_setup(df_1d, df_15m, df_5m, mode=mode, direction=direction)
        short_name = sym.replace("NSE:", "").replace("-EQ", "")
        res["Symbol"] = short_name
        res["Chart"] = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
        rows.append(res)

    if not rows:
        return pd.DataFrame()

    out = pd.DataFrame(rows)
    cols = ["Symbol", "Direction", "MTF_Score", "Verdict", "RVOL", "1D", "15m", "5m", "LTP", "SL_Ref", "Notes", "Chart"]
    return out[cols].sort_values(by=["MTF_Score", "RVOL"], ascending=False).reset_index(drop=True)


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


def detect_pre_momentum_5m(
    df_5m,
    df_daily=None,
    vol_mult=1.25,
    squeeze_pct=1.4,
    near_level_pct=0.6,
    min_rsi_5m=50.0,
    require_vwap_ema=True,
    require_orb_or_pdhl_vol=False,
    max_open_gap_pct=1.0,
    max_already_moved_pct=2.0,
):
    if df_5m is None or df_5m.empty or len(df_5m) < 12:
        return None

    df_calc = df_5m.copy()
    df_calc["RSI_5m"] = compute_rsi(df_calc["close"], 14)
    df_calc["EMA_9"] = df_calc["close"].ewm(span=9, adjust=False).mean()
    df_calc["EMA_20"] = df_calc["close"].ewm(span=20, adjust=False).mean()

    last_date = df_calc["datetime"].dt.date.iloc[-1]
    day_df = df_calc[df_calc["datetime"].dt.date == last_date].reset_index(drop=True)
    if len(day_df) < 2:
        return None

    pdh, pdl, prev_close = None, None, None
    if df_daily is not None and not df_daily.empty:
        prev_d = df_daily[df_daily["datetime"].dt.date < last_date]
        if not prev_d.empty:
            pdh = float(prev_d["high"].iloc[-1])
            pdl = float(prev_d["low"].iloc[-1])
            prev_close = float(prev_d["close"].iloc[-1])

    open_gap_pct = 0.0
    now_chg_pct = 0.0
    if prev_close and prev_close > 0:
        today_open = float(day_df["open"].iloc[0])
        open_gap_pct = ((today_open - prev_close) / prev_close) * 100.0
        if abs(open_gap_pct) > max_open_gap_pct:
            return None
        now_chg_pct = ((float(day_df["close"].iloc[-1]) - prev_close) / prev_close) * 100.0
        if abs(now_chg_pct) > max_already_moved_pct:
            return None

    typical_price = (day_df["high"] + day_df["low"] + day_df["close"]) / 3.0
    cum_pv = (typical_price * day_df["volume"]).cumsum()
    cum_vol = day_df["volume"].cumsum().replace(0, float("nan"))
    day_df["VWAP"] = (cum_pv / cum_vol).fillna(day_df["close"])

    orb_bar = day_df.iloc[0]
    orb_high = float(orb_bar["high"])
    orb_low = float(orb_bar["low"])

    cur = day_df.iloc[-1]
    prev_bars = df_calc.iloc[-10:-1]
    if prev_bars.empty:
        return None

    avg_vol = float(prev_bars["volume"].mean())
    cur_vol = float(cur["volume"])
    vol_ratio = round(cur_vol / avg_vol, 2) if avg_vol > 0 else 1.0

    recent_day = day_df.iloc[-6:] if len(day_df) >= 6 else day_df
    cons_high = float(recent_day["high"].max())
    cons_low = float(recent_day["low"].min())
    cons_range_pct = ((cons_high - cons_low) / cons_low) * 100.0 if cons_low > 0 else 999.0

    c_close = float(cur["close"])
    c_open = float(cur["open"])
    rsi_now = float(cur["RSI_5m"])
    vwap_now = float(cur["VWAP"])
    ema9_now = float(cur["EMA_9"])
    ema20_now = float(cur["EMA_20"])

    dist_cons_high = ((cons_high - c_close) / cons_high) * 100.0 if cons_high > 0 else 999.0
    dist_cons_low = ((c_close - cons_low) / cons_low) * 100.0 if cons_low > 0 else 999.0

    near_orb_high = orb_high > 0 and (-0.40 <= ((orb_high - c_close) / orb_high) * 100.0 <= near_level_pct)
    near_orb_low = orb_low > 0 and (-0.40 <= ((c_close - orb_low) / orb_low) * 100.0 <= near_level_pct)

    near_pdh = pdh is not None and pdh > 0 and (-0.40 <= ((pdh - c_close) / pdh) * 100.0 <= near_level_pct)
    near_pdl = pdl is not None and pdl > 0 and (-0.40 <= ((c_close - pdl) / pdl) * 100.0 <= near_level_pct)

    is_squeeze = cons_range_pct <= squeeze_pct
    vol_building = vol_ratio >= vol_mult

    bull_vwap_ema_ok = (c_close >= vwap_now) and (c_close >= ema9_now * 0.997) and (ema9_now >= ema20_now * 0.996)
    bear_vwap_ema_ok = (c_close <= vwap_now) and (c_close <= ema9_now * 1.003) and (ema9_now <= ema20_now * 1.004)

    bull_orb_or_pdh = near_orb_high or near_pdh
    bear_orb_or_pdl = near_orb_low or near_pdl

    bull_level_ok = bull_orb_or_pdh if require_orb_or_pdhl_vol else ((-0.40 <= dist_cons_high <= near_level_pct) or bull_orb_or_pdh)
    bull_trend_ok = (not require_vwap_ema) or bull_vwap_ema_ok
    bull_momentum = (c_close >= c_open * 0.998) and (rsi_now >= min_rsi_5m)

    if vol_building and is_squeeze and bull_level_ok and bull_trend_ok and bull_momentum:
        reasons = [f"Open {round(open_gap_pct, 2)}%", f"Now {round(now_chg_pct, 2)}%", f"Vol {vol_ratio}x", f"Range {round(cons_range_pct, 2)}%", f"RSI {round(rsi_now, 1)}"]
        if bull_vwap_ema_ok:
            reasons.append("Above VWAP & 9/20 EMA")
        if near_orb_high:
            reasons.append("9:15–9:20 ORB High Zone")
        if near_pdh:
            reasons.append("Prev Day High Zone")
        return {
            "Trade_Type": "⚡ Intraday",
            "Signal": "🟢 Pre-Bullish",
            "Time": cur["datetime"].strftime("%H:%M"),
            "Open_Gap_%": round(open_gap_pct, 2),
            "Now_Chg_%": round(now_chg_pct, 2),
            "LTP": round(c_close, 2),
            "VWAP": round(vwap_now, 2),
            "5m_Vol_x": vol_ratio,
            "Range_%": round(cons_range_pct, 2),
            "RSI_5m": round(rsi_now, 1),
            "Setup": " | ".join(reasons),
        }

    bear_level_ok = bear_orb_or_pdl if require_orb_or_pdhl_vol else ((-0.40 <= dist_cons_low <= near_level_pct) or bear_orb_or_pdl)
    bear_trend_ok = (not require_vwap_ema) or bear_vwap_ema_ok
    bear_momentum = (c_close <= c_open * 1.002) and (rsi_now <= (100.0 - min_rsi_5m))

    if vol_building and is_squeeze and bear_level_ok and bear_trend_ok and bear_momentum:
        reasons = [f"Open {round(open_gap_pct, 2)}%", f"Now {round(now_chg_pct, 2)}%", f"Vol {vol_ratio}x", f"Range {round(cons_range_pct, 2)}%", f"RSI {round(rsi_now, 1)}"]
        if bear_vwap_ema_ok:
            reasons.append("Below VWAP & 9/20 EMA")
        if near_orb_low:
            reasons.append("9:15–9:20 ORB Low Zone")
        if near_pdl:
            reasons.append("Prev Day Low Zone")
        return {
            "Trade_Type": "⚡ Intraday",
            "Signal": "🔴 Pre-Bearish",
            "Time": cur["datetime"].strftime("%H:%M"),
            "Open_Gap_%": round(open_gap_pct, 2),
            "Now_Chg_%": round(now_chg_pct, 2),
            "LTP": round(c_close, 2),
            "VWAP": round(vwap_now, 2),
            "5m_Vol_x": vol_ratio,
            "Range_%": round(cons_range_pct, 2),
            "RSI_5m": round(rsi_now, 1),
            "Setup": " | ".join(reasons),
        }

    return None


def run_index_background_alerts(fyers, tg_token, tg_chat_id, ntfy_topic, state, sent_set):
    indices_config = [
        ("NIFTY 50", "NSE:NIFTY50-INDEX", 100),
        ("BANKNIFTY", "NSE:NIFTYBANK-INDEX", 500),
    ]
    cnt = 0
    for label, sym, r_step in indices_config:
        try:
            summary, _ = fetch_index_oi_sr(fyers, sym, strike_count=12)
            ev_list = detect_index_level_events(
                fyers=fyers,
                index_label=label,
                index_symbol=sym,
                oi_summary=summary,
                lookback_days=5,
                tol_pct=0.12,
                round_step=r_step,
            )
            for ev in ev_list:
                d_key = f"IDX|{ev['Index']}|{ev['Level_Name']}|{ev['Action_&_Pattern']}|{ev['Time']}"
                tg_msg = (
                    f"<b>{ev['Signal']} Index Alert: {ev['Index']}</b>\n"
                    f"Spot: <b>{ev['Spot_Close']}</b> | Time: {ev['Time']}\n"
                    f"Level: <b>{ev['Level_Name']}</b> ({ev['Level_Price']})\n"
                    f"Trigger: {ev['Action_&_Pattern']}"
                )
                p_title = f"{ev['Signal']} {ev['Index']}: {ev['Level_Name']}"
                p_body = f"Spot {ev['Spot_Close']} | {ev['Action_&_Pattern']} ({ev['Time']})"
                a_row = {
                    "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                    "trade_type": "📊 Index",
                    "stock": ev["Index"],
                    "bias": ev["Signal"],
                    "ltp": ev["Spot_Close"],
                    "detail": f"{ev['Level_Name']} ({ev['Level_Price']}) — {ev['Action_&_Pattern']}",
                }
                if dispatch_unique_notification(d_key, tg_token, tg_chat_id, ntfy_topic, tg_msg, p_title, p_body, a_row, sent_set, state):
                    cnt += 1
        except Exception:
            pass
    return cnt


def run_background_alert_cycle(
    stock_universe,
    cid,
    token,
    tg_token,
    tg_chat_id,
    ntfy_topic,
    min_vol_mult=1.15,
    enable_smc_intraday=True,
    max_open_gap_pct=1.0,
    max_already_moved_pct=2.0,
    enable_1d_5m_confirm=True,
    enable_pre_momentum=True,
    pre_vol_mult=1.25,
    pre_squeeze_pct=1.4,
    pre_near_pct=0.6,
    pre_min_rsi=50.0,
    require_vwap_ema=True,
    require_orb_or_pdhl_vol=False,
    enable_swing_pattern_pullback=True,
    enable_n500_5rule=True,
    n500_min_price=50.0,
    n500_max_price=50000.0,
    n500_min_vol_ratio=0.8,
    n500_min_turnover=5_00_00_000,
    n500_support_tol=0.025,
    n500_exclude_bearish=True,
    include_indices=True,
    enforce_time_windows=True,
):
    if not cid or not token:
        return 0, "Fyers API / Token उपलब्ध नाही."

    now_ist = datetime.now(IST)
    cur_t = now_ist.time()
    in_intraday_morning_window = (dt_time(9, 15) <= cur_t <= dt_time(9, 45)) if enforce_time_windows else True
    in_swing_afternoon_window = (dt_time(15, 0) <= cur_t <= dt_time(15, 25)) if enforce_time_windows else True

    fyers = fyersModel.FyersModel(client_id=cid, is_async=False, token=token, log_path="")
    state = load_alert_state()
    sent_set = set(state.get("sent_keys", []))
    new_count = 0

    if include_indices:
        new_count += run_index_background_alerts(fyers, tg_token, tg_chat_id, ntfy_topic, state, sent_set)

    need_long_daily = enable_n500_5rule or enable_swing_pattern_pullback

    for idx_u, item in enumerate(stock_universe):
        fyers_symbol, short_name, sector = item[0], item[1], item[2]
        try:
            df_d = get_candles(fyers, fyers_symbol, "D", 320 if need_long_daily else 45)
            df_5m_raw = get_candles(fyers, fyers_symbol, "5", 7)
            df_5m = get_closed_5m_df(df_5m_raw)
            if df_5m.empty:
                df_5m = df_5m_raw
            df_15m = get_candles(fyers, fyers_symbol, "15", 7)

            tv_link = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
            ltp = round(float(df_5m["close"].iloc[-1]), 2) if not df_5m.empty else 0.0

            if enable_smc_intraday and in_intraday_morning_window and not df_d.empty and not df_5m.empty:
                smc_hit = detect_smart_money_intraday_pre_move(
                    df_daily=df_d,
                    df_5m=df_5m,
                    max_open_gap_pct=max_open_gap_pct,
                    max_already_moved_pct=max_already_moved_pct,
                    min_vol_mult=pre_vol_mult,
                    squeeze_pct=pre_squeeze_pct,
                    min_rsi_5m=pre_min_rsi,
                )
                if smc_hit:
                    s_bias = "Bullish" if smc_hit["Signal"].startswith("🟢") else "Bearish"
                    dedup_key = f"{short_name}|{s_bias}|SMC_Intraday"
                    tg_text = (
                        f"<b>⚡ [INTRADAY - 9:45 Window] {smc_hit['Signal']}: {short_name}</b> ({sector})\n"
                        f"Type: <b>Intraday</b> | Open Gap: {smc_hit['Open_Gap_%']:+}% | Now: {smc_hit['Now_Chg_%']:+}%\n"
                        f"LTP: <b>₹{smc_hit['LTP']}</b> | VWAP: ₹{smc_hit['VWAP']} | Time: {smc_hit['Time']}\n"
                        f"Setup: {smc_hit['Setup']}\n"
                        f"<a href='{tv_link}'>Open Chart</a>"
                    )
                    push_title = f"[INTRADAY] {smc_hit['Signal']}: {short_name} ₹{smc_hit['LTP']}"
                    push_body = f"{smc_hit['Setup']} ({smc_hit['Time']})"
                    alert_row = {
                        "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                        "trade_type": "⚡ Intraday",
                        "stock": short_name,
                        "bias": smc_hit["Signal"],
                        "ltp": smc_hit["LTP"],
                        "detail": smc_hit["Setup"],
                    }
                    if dispatch_unique_notification(dedup_key, tg_token, tg_chat_id, ntfy_topic, tg_text, push_title, push_body, alert_row, sent_set, state):
                        new_count += 1

            if enable_pre_momentum and in_intraday_morning_window and not df_5m.empty:
                pre_hit = detect_pre_momentum_5m(
                    df_5m=df_5m,
                    df_daily=df_d,
                    vol_mult=pre_vol_mult,
                    squeeze_pct=pre_squeeze_pct,
                    near_level_pct=pre_near_pct,
                    min_rsi_5m=pre_min_rsi,
                    require_vwap_ema=require_vwap_ema,
                    require_orb_or_pdhl_vol=require_orb_or_pdhl_vol,
                    max_open_gap_pct=max_open_gap_pct,
                    max_already_moved_pct=max_already_moved_pct,
                )
                if pre_hit:
                    p_bias = "Bullish" if pre_hit["Signal"].startswith("🟢") else "Bearish"
                    dedup_key = f"{short_name}|{p_bias}|PreMom|{pre_hit['Time']}"
                    tg_text = (
                        f"<b>⚡ [INTRADAY] {pre_hit['Signal']}: {short_name}</b> ({sector})\n"
                        f"Type: <b>Intraday</b> | LTP: <b>₹{pre_hit['LTP']}</b> | VWAP: ₹{pre_hit['VWAP']} | Time: {pre_hit['Time']}\n"
                        f"Setup: {pre_hit['Setup']}\n"
                        f"<a href='{tv_link}'>Open Chart</a>"
                    )
                    push_title = f"[INTRADAY] {pre_hit['Signal']}: {short_name} ₹{pre_hit['LTP']}"
                    push_body = f"{pre_hit['Setup']} ({pre_hit['Time']})"
                    alert_row = {
                        "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                        "trade_type": "⚡ Intraday",
                        "stock": short_name,
                        "bias": pre_hit["Signal"],
                        "ltp": pre_hit["LTP"],
                        "detail": pre_hit["Setup"],
                    }
                    if dispatch_unique_notification(dedup_key, tg_token, tg_chat_id, ntfy_topic, tg_text, push_title, push_body, alert_row, sent_set, state):
                        new_count += 1

            if enable_1d_5m_confirm and in_intraday_morning_window and not df_d.empty and not df_5m.empty:
                bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=min_vol_mult)
                if bias:
                    confirmed, trig_time = check_5min_confirmation(df_5m, bias, full_day=True)
                    op_ok, op_info = check_first_15m_to_next_5m(df_15m, df_5m, bias)

                    if confirmed or op_ok:
                        tag_type = "5m_Confirm" if confirmed else "15m_to_5m"
                        dedup_key = f"{short_name}|{bias}|{tag_type}|{trig_time or op_info}"
                        detail_str = f"5m Confirm: {trig_time}" if confirmed else f"15m->5m: {op_info}"
                        tg_text = (
                            f"<b>{'🟢 Bullish' if bias == 'Bullish' else '🔴 Bearish'} [INTRADAY]: {short_name}</b> ({sector})\n"
                            f"Type: <b>Intraday</b> | LTP: <b>₹{ltp}</b> | 1D Vol: <b>{rel_vol}x</b>\n"
                            f"Pattern: {pattern_name} | {detail_str}\n"
                            f"<a href='{tv_link}'>Open Chart</a>"
                        )
                        push_title = f"[INTRADAY] {'BULLISH' if bias == 'Bullish' else 'BEARISH'}: {short_name} ₹{ltp}"
                        push_body = f"{pattern_name} | 1D Vol {rel_vol}x | {detail_str}"
                        alert_row = {
                            "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                            "trade_type": "⚡ Intraday",
                            "stock": short_name,
                            "bias": bias,
                            "ltp": ltp,
                            "detail": detail_str,
                        }
                        if dispatch_unique_notification(dedup_key, tg_token, tg_chat_id, ntfy_topic, tg_text, push_title, push_body, alert_row, sent_set, state):
                            new_count += 1

            if enable_swing_pattern_pullback and in_swing_afternoon_window and not df_d.empty:
                sw_row = detect_swing_bullish_pattern_and_pullback(
                    df_daily=df_d,
                    min_vol_ratio=n500_min_vol_ratio,
                )
                if sw_row:
                    dedup_key = f"{short_name}|Swing1DPatternPullback|{sw_row['1D_Pattern']}"
                    tg_text = (
                        f"<b>📈 [SWING TRADE - 3:00–3:25 PM] {short_name}</b> ({sector})\n"
                        f"Type: <b>Swing Trade</b> | Close: <b>₹{sw_row['Close']}</b> (Pattern High ₹{sw_row['Pattern_High']} वर Close)\n"
                        f"Setup: {sw_row['Setup']}\n"
                        f"<a href='{tv_link}'>Open Chart</a>"
                    )
                    push_title = f"[SWING TRADE] {short_name} ₹{sw_row['Close']}"
                    push_body = sw_row["Setup"]
                    alert_row = {
                        "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                        "trade_type": "📈 Swing Trade",
                        "stock": short_name,
                        "bias": sw_row["Signal"],
                        "ltp": sw_row["Close"],
                        "detail": sw_row["Setup"],
                    }
                    if dispatch_unique_notification(dedup_key, tg_token, tg_chat_id, ntfy_topic, tg_text, push_title, push_body, alert_row, sent_set, state):
                        new_count += 1

            if enable_n500_5rule and in_swing_afternoon_window and not df_d.empty:
                n_row = evaluate_nifty500_stock(
                    symbol=fyers_symbol,
                    df=df_d,
                    min_price=n500_min_price,
                    max_price=n500_max_price,
                    min_vol_ratio=n500_min_vol_ratio,
                    min_turnover=n500_min_turnover,
                    support_tol=n500_support_tol,
                )
                if n_row and not (n500_exclude_bearish and str(n_row.get("News Sentiment", "")).startswith("🔴 Bearish")):
                    dedup_key = f"{short_name}|5RuleSetup|{n_row['Support_EMA']}|{n_row['Yest_Pattern']}"
                    detail_str = f"{n_row['Support_EMA']} | {n_row['Yest_Pattern']} | Vol {n_row['Vol_Spike_x']}x"
                    tg_text = (
                        f"<b>🎯 [SWING TRADE - 5-Rule] {short_name}</b> ({sector})\n"
                        f"Type: <b>Swing Trade</b> | Close: <b>₹{n_row['Close']}</b> | {detail_str}\n"
                        f"RSI: {n_row['RSI_Yest_to_Now']}\n"
                        f"<a href='{tv_link}'>Open Chart</a>"
                    )
                    push_title = f"[SWING TRADE] 5-Rule: {short_name} ₹{n_row['Close']}"
                    push_body = detail_str
                    alert_row = {
                        "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                        "trade_type": "📈 Swing Trade",
                        "stock": short_name,
                        "bias": "🎯 5-Rule Match",
                        "ltp": n_row["Close"],
                        "detail": detail_str,
                    }
                    if dispatch_unique_notification(dedup_key, tg_token, tg_chat_id, ntfy_topic, tg_text, push_title, push_body, alert_row, sent_set, state):
                        new_count += 1

            if (idx_u + 1) % 15 == 0:
                time.sleep(0.1)
        except Exception:
            pass

    state["sent_keys"] = list(sent_set)
    state["last_bg_run"] = datetime.now(IST).strftime("%d-%b-%Y %I:%M:%S %p IST")
    save_alert_state(state)
    return new_count, "OK"


def _server_background_worker(universe_snapshot):
    while True:
        try:
            now_ist = datetime.now(IST)
            st_cfg = load_store()
            today_d = now_ist.strftime("%Y-%m-%d")
            token_ok = bool(st_cfg.get("access_token")) and (st_cfg.get("token_date") == today_d)
            worker_on = bool(st_cfg.get("bg_worker_enabled", True))
            full_day_on = bool(st_cfg.get("bg_scan_full_day", True))

            cur_t = now_ist.time()
            # Strictly only run during active NSE trading windows (9:15–9:45 AM & 3:00–3:25 PM, or indices up to 3:30 PM)
            # Outside 3:30 PM, background worker pauses completely to preserve Fyers 5,000 req/day quota for post-market analysis
            in_intraday_win = (dt_time(9, 15) <= cur_t <= dt_time(9, 45))
            in_swing_win = (dt_time(15, 0) <= cur_t <= dt_time(15, 25))
            in_market = (now_ist.weekday() < 5) and (in_intraday_win or in_swing_win or (full_day_on and dt_time(9, 15) <= cur_t <= dt_time(15, 30)))

            if worker_on and token_ok and in_market:
                run_background_alert_cycle(
                    stock_universe=universe_snapshot,
                    cid=st_cfg.get("client_id", "").strip(),
                    token=st_cfg.get("access_token", "").strip(),
                    tg_token=st_cfg.get("telegram_bot_token", "").strip(),
                    tg_chat_id=st_cfg.get("telegram_chat_id", "").strip(),
                    ntfy_topic=st_cfg.get("ntfy_topic", "").strip(),
                    min_vol_mult=1.15,
                    enable_smc_intraday=True,
                    max_open_gap_pct=1.0,
                    max_already_moved_pct=2.0,
                    enable_1d_5m_confirm=True,
                    enable_pre_momentum=True,
                    require_orb_or_pdhl_vol=False,
                    enable_swing_pattern_pullback=True,
                    enable_n500_5rule=True,
                    include_indices=True,
                    enforce_time_windows=True,
                )
        except Exception:
            pass

        now_sec = datetime.now(IST)
        sleep_secs = 900 - ((now_sec.minute % 15) * 60 + now_sec.second) + 5
        if sleep_secs < 15:
            sleep_secs += 900
        time.sleep(sleep_secs)


@st.cache_resource
def start_persistent_bg_worker(universe_tuple):
    t = threading.Thread(target=_server_background_worker, args=(list(universe_tuple),), daemon=True)
    t.start()
    return True


def _scan_single_stock_worker(item, params):
    fyers_symbol, short_name, sector, src_tag = item
    fyers = fyersModel.FyersModel(client_id=params["cid"], is_async=False, token=params["token"], log_path="")
    need_long_daily = params["enable_n500_5rule"] or params["enable_swing_pattern_pullback"]
    need_intraday = params["enable_smc_intraday"] or params["enable_pre_momentum"] or params["enable_1d_5m_confirm"]

    out = {
        "short_name": short_name,
        "src_tag": src_tag,
        "sector": sector,
        "df_ok": False,
        "within_open_gap": False,
        "smc": None,
        "pre": None,
        "swing": None,
        "five_rule": None,
        "confirm_5m": None,
        "bull_15_5": None,
        "bear_15_5": None,
        "error": None,
    }

    try:
        df_d = get_candles(fyers, fyers_symbol, "D", 320 if need_long_daily else 30)
        if df_d.empty:
            return out
        out["df_ok"] = True

        df_5m = pd.DataFrame()
        df_15m = pd.DataFrame()
        if need_intraday:
            df_5m_raw = get_candles(fyers, fyers_symbol, "5", 5)
            df_5m = get_closed_5m_df(df_5m_raw)
            if df_5m.empty:
                df_5m = df_5m_raw
            if params["enable_1d_5m_confirm"]:
                df_15m = get_candles(fyers, fyers_symbol, "15", 5)

        tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
        bias_filter = params["bias_filter"]

        if not df_5m.empty and len(df_d) >= 2:
            last_dt = df_5m["datetime"].dt.date.iloc[-1]
            prev_d = df_d[df_d["datetime"].dt.date < last_dt]
            day_5m = df_5m[df_5m["datetime"].dt.date == last_dt]
            if not prev_d.empty and not day_5m.empty:
                p_cl = float(prev_d["close"].iloc[-1])
                t_op = float(day_5m["open"].iloc[0])
                if p_cl > 0 and abs(((t_op - p_cl) / p_cl) * 100.0) <= params["max_open_gap_pct"]:
                    out["within_open_gap"] = True

        if params["enable_smc_intraday"] and not df_5m.empty:
            smc_hit = detect_smart_money_intraday_pre_move(
                df_daily=df_d,
                df_5m=df_5m,
                max_open_gap_pct=params["max_open_gap_pct"],
                max_already_moved_pct=params["max_already_moved_pct"],
                min_vol_mult=params["pre_vol_mult"],
                squeeze_pct=params["pre_squeeze_pct"],
                min_rsi_5m=params["pre_min_rsi"],
            )
            if smc_hit:
                smc_is_bull = smc_hit["Signal"].startswith("🟢")
                if (
                    bias_filter == "दोन्ही (Bullish & Bearish)"
                    or (bias_filter == "फक्त Bullish" and smc_is_bull)
                    or (bias_filter == "फक्त Bearish" and not smc_is_bull)
                ):
                    out["smc"] = {
                        "Trade_Type": "⚡ Intraday",
                        "Signal": smc_hit["Signal"],
                        "Stock": short_name,
                        "Group": src_tag,
                        "Sector": sector,
                        "Time": smc_hit["Time"],
                        "Open_Gap_%": smc_hit["Open_Gap_%"],
                        "Now_Chg_%": smc_hit["Now_Chg_%"],
                        "LTP": smc_hit["LTP"],
                        "VWAP": smc_hit["VWAP"],
                        "5m_Vol_x": smc_hit["5m_Vol_x"],
                        "Setup": smc_hit["Setup"],
                        "Chart": tv_url,
                    }

        if params["enable_pre_momentum"] and not df_5m.empty:
            p_hit = detect_pre_momentum_5m(
                df_5m=df_5m,
                df_daily=df_d,
                vol_mult=params["pre_vol_mult"],
                squeeze_pct=params["pre_squeeze_pct"],
                near_level_pct=params["pre_near_pct"],
                min_rsi_5m=params["pre_min_rsi"],
                require_vwap_ema=params["require_vwap_ema"],
                require_orb_or_pdhl_vol=params["require_orb_or_pdhl_vol"],
                max_open_gap_pct=params["max_open_gap_pct"],
                max_already_moved_pct=params["max_already_moved_pct"],
            )
            if p_hit:
                p_is_bull = p_hit["Signal"].startswith("🟢")
                if (
                    bias_filter == "दोन्ही (Bullish & Bearish)"
                    or (bias_filter == "फक्त Bullish" and p_is_bull)
                    or (bias_filter == "फक्त Bearish" and not p_is_bull)
                ):
                    out["pre"] = {
                        "Trade_Type": "⚡ Intraday",
                        "Signal": p_hit["Signal"],
                        "Stock": short_name,
                        "Group": src_tag,
                        "Sector": sector,
                        "Time": p_hit["Time"],
                        "Open_Gap_%": p_hit["Open_Gap_%"],
                        "Now_Chg_%": p_hit["Now_Chg_%"],
                        "LTP": p_hit["LTP"],
                        "VWAP": p_hit["VWAP"],
                        "5m_Vol_x": p_hit["5m_Vol_x"],
                        "Range_%": p_hit["Range_%"],
                        "RSI_5m": p_hit["RSI_5m"],
                        "Setup": p_hit["Setup"],
                        "Chart": tv_url,
                    }

        if params["enable_swing_pattern_pullback"]:
            sw_row = detect_swing_bullish_pattern_and_pullback(
                df_daily=df_d,
                min_vol_ratio=params["min_vol_ratio"],
                pullback_ema_tol=params["support_tol"],
            )
            if sw_row:
                out["swing"] = {
                    "Trade_Type": "📈 Swing Trade",
                    "Signal": sw_row["Signal"],
                    "Stock": short_name,
                    "Group": src_tag,
                    "Sector": sector,
                    "Close": sw_row["Close"],
                    "Pattern_High": sw_row["Pattern_High"],
                    "Day_Chg_%": sw_row["Day_Chg_%"],
                    "1D_Pattern": sw_row["1D_Pattern"],
                    "Pullback": sw_row["Pullback_Status"],
                    "RSI_1D": sw_row["RSI_1D"],
                    "Vol_x": sw_row["Vol_x"],
                    "Setup": sw_row["Setup"],
                    "Chart": tv_url,
                }

        if params["enable_n500_5rule"]:
            n_row = evaluate_nifty500_stock(
                symbol=fyers_symbol,
                df=df_d,
                min_price=params["min_price"],
                max_price=params["max_price"],
                min_vol_ratio=params["min_vol_ratio"],
                min_turnover=params["min_turnover"],
                support_tol=params["support_tol"],
            )
            if n_row and not (params["exclude_bearish"] and str(n_row.get("News Sentiment", "")).startswith("🔴 Bearish")):
                n_row["Stock"] = short_name
                n_row["Group"] = src_tag
                out["five_rule"] = n_row

        if params["enable_1d_5m_confirm"] and not df_5m.empty:
            bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=params["min_vol_mult"])
            if bias:
                is_bull = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bullish") and bias == "Bullish"
                is_bear = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bearish") and bias == "Bearish"
                if is_bull or is_bear:
                    sig_label = "🟢 Bullish" if bias == "Bullish" else "🔴 Bearish"
                    confirmed, trig_time = check_5min_confirmation(df_5m, bias, full_day=True)
                    if confirmed:
                        out["confirm_5m"] = {
                            "Trade_Type": "⚡ Intraday",
                            "Signal": sig_label,
                            "Stock": short_name,
                            "Group": src_tag,
                            "Sector": sector,
                            "1D_Pattern": pattern_name,
                            "5m_Confirm_Time": trig_time,
                            "LTP": round(df_5m["close"].iloc[-1], 2),
                            "1D_Vol": f"{rel_vol}x",
                            "Chart": tv_url
                        }
                    op_ok, op_info = check_first_15m_to_next_5m(df_15m, df_5m, bias)
                    if op_ok:
                        row_item = {
                            "Trade_Type": "⚡ Intraday",
                            "Stock": short_name,
                            "Group": src_tag,
                            "Sector": sector,
                            "1D_Pattern": pattern_name,
                            "15m_to_5m_Close": op_info,
                            "LTP": round(df_5m["close"].iloc[-1], 2),
                            "1D_Vol": f"{rel_vol}x",
                            "Chart": tv_url
                        }
                        if bias == "Bullish":
                            out["bull_15_5"] = row_item
                        else:
                            out["bear_15_5"] = row_item
    except Exception as e:
        out["error"] = f"{short_name}: {e}"

    return out




def _fetch_nse_top_gainers_losers_fallback(stock_universe, min_pct=2.0, max_pct=10.0, bias_choice="दोन्ही", max_stocks=6):
    """
    Fallback when Fyers live quotes returns 0 (e.g. late night / post-market hours).
    Fetches official NSE Nifty 500 equity data to find real Top Gainers & Losers in the 2%–10% band,
    mapped directly to the user's `stock_universe`.
    """
    gainers = []
    losers = []
    short_to_item = {it[1]: it for it in stock_universe}
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.nseindia.com/market-data/live-equity-market",
        }
        sess = requests.Session()
        sess.get("https://www.nseindia.com", headers=headers, timeout=6)
        resp = sess.get("https://www.nseindia.com/api/equity-stockIndices?index=NIFTY%20500", headers=headers, timeout=8)
        if resp.status_code == 200:
            payload = resp.json()
            for row in payload.get("data", []):
                sym = str(row.get("symbol", "")).strip().upper()
                if sym in ("NIFTY 500", "") or sym not in short_to_item:
                    continue
                p_chg = row.get("pChange")
                if p_chg is None:
                    continue
                p_chg = float(p_chg)
                if min_pct <= abs(p_chg) <= max_pct:
                    rec = (abs(p_chg), p_chg, short_to_item[sym])
                    if p_chg >= min_pct:
                        gainers.append(rec)
                    elif p_chg <= -min_pct:
                        losers.append(rec)
    except Exception:
        pass

    gainers.sort(key=lambda x: x[0], reverse=True)
    losers.sort(key=lambda x: x[0], reverse=True)

    selected = []
    if bias_choice.startswith("फक्त Bullish"):
        selected = [x[2] for x in gainers[:max_stocks]]
    elif bias_choice.startswith("फक्त Bearish"):
        selected = [x[2] for x in losers[:max_stocks]]
    else:
        half_g = max_stocks // 2
        half_l = max_stocks - half_g
        selected = [x[2] for x in gainers[:half_g]] + [x[2] for x in losers[:half_l]]
        if len(selected) < max_stocks:
            used = {x[0] for x in selected}
            rem = sorted(gainers[half_g:] + losers[half_l:], key=lambda x: x[0], reverse=True)
            for _, _, it in rem:
                if it[0] not in used:
                    selected.append(it)
                    used.add(it[0])
                    if len(selected) >= max_stocks:
                        break

    return selected[:max_stocks], len(gainers), len(losers)


def _fetch_bulk_quotes_movers(fyers, stock_universe, min_pct=2.0, max_pct=10.0, bias_choice="दोन्ही", max_stocks=6):
    """
    Identifies Top Gainers & Top Losers moving between `min_pct`% and `max_pct`% (capped at `max_stocks` <= 6).
    Uses zero-quota NSE snapshot first when market is closed (after 3:30 PM IST) to preserve Fyers 5,000 req/day quota,
    and automatically falls back to NSE if Fyers returns rate/daily limit (-360).
    Returns (selected_items_max_6, total_gainers_in_band, total_losers_in_band, quote_api_error).
    """
    now_ist = datetime.now(IST)
    is_market_open = (now_ist.weekday() < 5) and (dt_time(9, 15) <= now_ist.time() <= dt_time(15, 35))
    if not is_market_open:
        nse_sel, nse_g, nse_l = _fetch_nse_top_gainers_losers_fallback(
            stock_universe=stock_universe,
            min_pct=min_pct,
            max_pct=max_pct,
            bias_choice=bias_choice,
            max_stocks=max_stocks,
        )
        if nse_sel:
            return nse_sel, nse_g, nse_l, None

    gainers = []
    losers = []
    quote_api_error = None
    chunk_size = 50
    sym_to_item = {it[0]: it for it in stock_universe}
    all_syms = [it[0] for it in stock_universe]

    for i in range(0, len(all_syms), chunk_size):
        batch = all_syms[i:i + chunk_size]
        try:
            res = fyers.quotes(data={"symbols": ",".join(batch)})
            if res.get("s") == "ok" and isinstance(res.get("d"), list):
                for entry in res["d"]:
                    if entry.get("s") != "ok":
                        continue
                    sym_name = entry.get("n", "")
                    v = entry.get("v", {}) or {}
                    chp = v.get("chp")
                    lp = float(v.get("lp") or 0.0)
                    prev_c = float(v.get("prev_close_price") or 0.0)
                    open_p = float(v.get("open_price") or 0.0)

                    if chp is None and prev_c > 0 and lp > 0:
                        chp = ((lp - prev_c) / prev_c) * 100.0
                    if chp is None:
                        continue
                    chp = float(chp)

                    body_pct = ((lp - open_p) / open_p) * 100.0 if (open_p > 0 and lp > 0) else chp
                    effective_pct = chp if abs(chp) >= abs(body_pct) else body_pct

                    if min_pct <= abs(effective_pct) <= max_pct and sym_name in sym_to_item:
                        item_tuple = sym_to_item[sym_name]
                        rec = (abs(effective_pct), effective_pct, item_tuple)
                        if effective_pct >= min_pct:
                            gainers.append(rec)
                        elif effective_pct <= -min_pct:
                            losers.append(rec)
            else:
                if quote_api_error is None:
                    quote_api_error = f"Fyers Quotes API Response: {res}"
        except Exception as e:
            if quote_api_error is None:
                quote_api_error = f"Fyers Quotes Exception: {e}"
        time.sleep(0.08)

    gainers.sort(key=lambda x: x[0], reverse=True)
    losers.sort(key=lambda x: x[0], reverse=True)

    selected = []
    if bias_choice.startswith("फक्त Bullish"):
        selected = [x[2] for x in gainers[:max_stocks]]
    elif bias_choice.startswith("फक्त Bearish"):
        selected = [x[2] for x in losers[:max_stocks]]
    else:
        half_g = max_stocks // 2
        half_l = max_stocks - half_g
        sel_g = [x[2] for x in gainers[:half_g]]
        sel_l = [x[2] for x in losers[:half_l]]
        selected = sel_g + sel_l
        if len(selected) < max_stocks:
            used = {x[0] for x in selected}
            rem_pool = sorted(gainers[half_g:] + losers[half_l:], key=lambda x: x[0], reverse=True)
            for _, _, it in rem_pool:
                if it[0] not in used:
                    selected.append(it)
                    used.add(it[0])
                    if len(selected) >= max_stocks:
                        break

    if not selected:
        nse_sel, nse_g, nse_l = _fetch_nse_top_gainers_losers_fallback(
            stock_universe=stock_universe,
            min_pct=min_pct,
            max_pct=max_pct,
            bias_choice=bias_choice,
            max_stocks=max_stocks,
        )
        if nse_sel:
            return nse_sel, nse_g, nse_l, quote_api_error

    return selected[:max_stocks], len(gainers), len(losers), quote_api_error


def _compute_parameter_fit_breakdown(df_d, lookback_days=14, bias="Bullish", min_pct=2.0, max_pct=10.0):
    """
    Calculates exact percentage fit (0% to 100%) for EACH individual parameter so the user can see
    how strongly each stock satisfies every parameter in the table:
      1. Momentum_Range_Fit_%  (How well the move fits the 2%–10% target band & close strength)
      2. Smart_Money_Fit_%     (Institutional Volume Accumulation/Distribution, Liquidity Sweep, FVG)
      3. Candlestick_Fit_%     (Engulfing, Hammer/Shooting Star, Marubozu, Harami in prior window)
      4. Chart_Pattern_Fit_%   (Tight Box Compression, Higher Lows/Lower Highs, Double Top/Bottom, EMA Pullback)
      5. Volume_Surge_Fit_%    (Today's volume expansion vs 20-day average)
      6. Overall_Fit_%         (Weighted overall parameter match %)
    Also returns detailed reasons list & signature codes.
    """
    if df_d is None or df_d.empty or len(df_d) < 6:
        return {
            "Momentum_Fit_%": 0.0,
            "Smart_Money_Fit_%": 0.0,
            "Candlestick_Fit_%": 0.0,
            "Chart_Pattern_Fit_%": 0.0,
            "Volume_Fit_%": 0.0,
            "Overall_Fit_%": 0.0,
            "reasons": [],
            "codes": set(),
            "param_summary": "",
        }

    df = df_d.copy().reset_index(drop=True)
    df["VOL_SMA_20"] = df["volume"].rolling(20, min_periods=3).mean()
    df["EMA_20"] = df["close"].ewm(span=20, adjust=False).mean()
    df["EMA_50"] = df["close"].ewm(span=50, adjust=False).mean()

    c_today = df.iloc[-1]
    c_yest = df.iloc[-2]
    prev_close = float(c_yest["close"])
    t_open = float(c_today["open"])
    t_high = float(c_today["high"])
    t_low = float(c_today["low"])
    t_close = float(c_today["close"])
    t_vol = float(c_today["volume"])

    day_chg = abs(((t_close - prev_close) / prev_close) * 100.0) if prev_close > 0 else 0.0
    body_chg = abs(((t_close - t_open) / t_open) * 100.0) if t_open > 0 else 0.0
    move_mag = max(day_chg, body_chg)
    day_rng = t_high - t_low
    close_pos = ((t_close - t_low) / day_rng) if day_rng > 0 else 0.5
    dir_close_strength = close_pos if bias == "Bullish" else (1.0 - close_pos)

    # 1. Momentum Parameter Fit % (2% to 10% ideal zone)
    if min_pct <= move_mag <= max_pct:
        band_pos = min((move_mag - min_pct) / max(max_pct - min_pct, 1.0), 1.0)
        mom_fit = round(min(100.0, 65.0 + (band_pos * 20.0) + (dir_close_strength * 15.0)), 1)
    elif move_mag > max_pct:
        mom_fit = round(max(40.0, 85.0 - (move_mag - max_pct) * 5.0), 1)
    else:
        mom_fit = round(max(0.0, (move_mag / max(min_pct, 0.1)) * 60.0), 1)

    # 2. Volume Surge Parameter Fit %
    avg_vol_base = float(df["VOL_SMA_20"].iloc[-2]) if pd.notna(df["VOL_SMA_20"].iloc[-2]) and df["VOL_SMA_20"].iloc[-2] > 0 else float(df["volume"].iloc[:-1].mean())
    vol_mult = round(t_vol / avg_vol_base, 2) if avg_vol_base > 0 else 1.0
    vol_fit = round(min(100.0, max(15.0, (vol_mult / 2.2) * 100.0)), 1)

    # Prior window excluding today's candle
    eff_lb = min(lookback_days, len(df) - 2)
    prior_df = df.iloc[-(eff_lb + 1):-1].reset_index(drop=True)

    reasons = []
    codes = set()
    sm_fit = 0.0
    cdl_fit = 0.0
    cht_fit = 0.0

    if len(prior_df) >= 2:
        # --- 3. SMART MONEY FOOTPRINTS FIT % ---
        sm_points = 0.0
        max_vol_row = prior_df.loc[prior_df["volume"].idxmax()]
        prior_max_vol_r = round(float(max_vol_row["volume"]) / avg_vol_base, 2) if avg_vol_base > 0 else 1.0
        max_vol_date = max_vol_row["datetime"].strftime("%d-%b")

        if prior_max_vol_r >= 1.35:
            if bias == "Bullish" and float(max_vol_row["close"]) >= float(max_vol_row["open"]):
                reasons.append(f"🏦 Smart Money Accumulation ({max_vol_date}: {prior_max_vol_r}x Vol)")
                codes.add("SM_VOL_BUY")
                sm_points += min(45.0, 25.0 + prior_max_vol_r * 8.0)
            elif bias == "Bearish" and float(max_vol_row["close"]) <= float(max_vol_row["open"]):
                reasons.append(f"🏦 Smart Money Distribution ({max_vol_date}: {prior_max_vol_r}x Vol)")
                codes.add("SM_VOL_SELL")
                sm_points += min(45.0, 25.0 + prior_max_vol_r * 8.0)

        prior_min_low = float(prior_df["low"].min())
        prior_max_high = float(prior_df["high"].max())
        for idx_r in range(1, len(prior_df)):
            r_prev = prior_df.iloc[idx_r - 1]
            r_cur = prior_df.iloc[idx_r]
            rng = float(r_cur["high"]) - float(r_cur["low"])
            if rng <= 0:
                continue
            body = abs(float(r_cur["close"]) - float(r_cur["open"]))
            lw = min(float(r_cur["open"]), float(r_cur["close"])) - float(r_cur["low"])
            uw = float(r_cur["high"]) - max(float(r_cur["open"]), float(r_cur["close"]))
            d_lbl = r_cur["datetime"].strftime("%d-%b")

            if bias == "Bullish" and float(r_cur["low"]) <= prior_min_low * 1.003 and lw >= max(body * 1.1, rng * 0.38) and float(r_cur["close"]) > float(r_prev["low"]):
                reasons.append(f"💧 Liquidity Sweep ({d_lbl})")
                codes.add("SM_SWEEP_BULL")
                sm_points += 35.0
                break
            if bias == "Bearish" and float(r_cur["high"]) >= prior_max_high * 0.997 and uw >= max(body * 1.1, rng * 0.38) and float(r_cur["close"]) < float(r_prev["high"]):
                reasons.append(f"💧 Liquidity Sweep ({d_lbl})")
                codes.add("SM_SWEEP_BEAR")
                sm_points += 35.0
                break

        for idx_f in range(2, len(prior_df)):
            b0, b1, b2 = prior_df.iloc[idx_f - 2], prior_df.iloc[idx_f - 1], prior_df.iloc[idx_f]
            d_lbl = b1["datetime"].strftime("%d-%b")
            if bias == "Bullish" and float(b2["low"]) > float(b0["high"]) and float(b1["close"]) > float(b1["open"]):
                reasons.append(f"⚡ Bullish FVG ({d_lbl})")
                codes.add("SM_FVG_BULL")
                sm_points += 30.0
                break
            if bias == "Bearish" and float(b2["high"]) < float(b0["low"]) and float(b1["close"]) < float(b1["open"]):
                reasons.append(f"⚡ Bearish FVG ({d_lbl})")
                codes.add("SM_FVG_BEAR")
                sm_points += 30.0
                break

        sm_fit = round(min(100.0, sm_points if sm_points > 0 else 20.0), 1)

        # --- 4. CANDLESTICK PATTERN FIT % ---
        cdl_points = 0.0
        candle_hits = []
        for idx_c in range(1, len(prior_df)):
            c0 = prior_df.iloc[idx_c - 1]
            c1 = prior_df.iloc[idx_c]
            o0, h0, l0, cl0 = float(c0["open"]), float(c0["high"]), float(c0["low"]), float(c0["close"])
            o1, h1, l1, cl1 = float(c1["open"]), float(c1["high"]), float(c1["low"]), float(c1["close"])
            rng1 = h1 - l1
            if rng1 <= 0:
                continue
            body1 = abs(cl1 - o1)
            lw1 = min(o1, cl1) - l1
            uw1 = h1 - max(o1, cl1)
            d_lbl = c1["datetime"].strftime("%d-%b")

            if bias == "Bullish":
                if (cl0 < o0) and (cl1 > o1) and (o1 <= cl0 * 1.003) and (cl1 >= o0 * 0.997):
                    candle_hits.append(f"Bullish Engulfing ({d_lbl})")
                    codes.add("CDL_BULL_ENGULF")
                    cdl_points += 55.0
                elif (lw1 >= max(body1 * 1.6, rng1 * 0.42)) and (uw1 <= rng1 * 0.28) and (cl1 >= l1 + rng1 * 0.50):
                    candle_hits.append(f"Hammer ({d_lbl})")
                    codes.add("CDL_HAMMER")
                    cdl_points += 50.0
                elif (cl1 > o1) and (body1 / rng1 >= 0.70):
                    candle_hits.append(f"Bullish Marubozu ({d_lbl})")
                    codes.add("CDL_BULL_MARU")
                    cdl_points += 45.0
                elif (cl0 < o0) and (cl1 > o1) and (o1 >= cl0) and (cl1 <= o0):
                    candle_hits.append(f"Bullish Harami ({d_lbl})")
                    codes.add("CDL_BULL_HARAMI")
                    cdl_points += 40.0
            else:
                if (cl0 > o0) and (cl1 < o1) and (o1 >= cl0 * 0.997) and (cl1 <= o0 * 1.003):
                    candle_hits.append(f"Bearish Engulfing ({d_lbl})")
                    codes.add("CDL_BEAR_ENGULF")
                    cdl_points += 55.0
                elif (uw1 >= max(body1 * 1.6, rng1 * 0.42)) and (lw1 <= rng1 * 0.28) and (cl1 <= h1 - rng1 * 0.50):
                    candle_hits.append(f"Shooting Star ({d_lbl})")
                    codes.add("CDL_SHOOTING_STAR")
                    cdl_points += 50.0
                elif (cl1 < o1) and (body1 / rng1 >= 0.70):
                    candle_hits.append(f"Bearish Marubozu ({d_lbl})")
                    codes.add("CDL_BEAR_MARU")
                    cdl_points += 45.0
                elif (cl0 > o0) and (cl1 < o1) and (o1 <= cl0) and (cl1 >= o0):
                    candle_hits.append(f"Bearish Harami ({d_lbl})")
                    codes.add("CDL_BEAR_HARAMI")
                    cdl_points += 40.0

        if candle_hits:
            unique_cdl = list(dict.fromkeys(candle_hits))[:2]
            reasons.append(f"🕯️ Candlestick: {', '.join(unique_cdl)}")
        cdl_fit = round(min(100.0, cdl_points if cdl_points > 0 else 15.0), 1)

        # --- 5. CHART PATTERN & STRUCTURE FIT % ---
        cht_points = 0.0
        w_high = float(prior_df["high"].max())
        w_low = float(prior_df["low"].min())
        w_range_pct = ((w_high - w_low) / w_low) * 100.0 if w_low > 0 else 99.0

        if w_range_pct <= 7.5:
            reasons.append(f"📐 Box Consolidation ({round(w_range_pct, 2)}% रेंज)")
            codes.add("CHT_CONSOLIDATION")
            cht_points += 45.0

        half_idx = len(prior_df) // 2
        first_half = prior_df.iloc[:half_idx]
        second_half = prior_df.iloc[half_idx:]
        if not first_half.empty and not second_half.empty:
            fh_low, sh_low = float(first_half["low"].min()), float(second_half["low"].min())
            fh_high, sh_high = float(first_half["high"].max()), float(second_half["high"].max())
            if bias == "Bullish":
                if sh_low > fh_low * 1.003:
                    reasons.append(f"📐 Higher Lows / Ascending Base (₹{round(fh_low, 1)}→₹{round(sh_low, 1)})")
                    codes.add("CHT_ASC_TRI")
                    cht_points += 45.0
                elif abs(sh_low - fh_low) / max(fh_low, 1.0) <= 0.01:
                    reasons.append(f"📐 Double Bottom (₹{round(sh_low, 1)})")
                    codes.add("CHT_DOUBLE_BOTTOM")
                    cht_points += 45.0
            else:
                if sh_high < fh_high * 0.997:
                    reasons.append(f"📐 Lower Highs / Descending Top (₹{round(fh_high, 1)}→₹{round(sh_high, 1)})")
                    codes.add("CHT_DESC_TRI")
                    cht_points += 45.0
                elif abs(sh_high - fh_high) / max(fh_high, 1.0) <= 0.01:
                    reasons.append(f"📐 Double Top (₹{round(sh_high, 1)})")
                    codes.add("CHT_DOUBLE_TOP")
                    cht_points += 45.0

        last_prior = prior_df.iloc[-1]
        ema20_val = float(last_prior["EMA_20"])
        ema50_val = float(last_prior["EMA_50"])
        if bias == "Bullish":
            if (abs(float(last_prior["low"]) - ema20_val) / max(ema20_val, 1.0) <= 0.02 and float(last_prior["close"]) >= ema20_val * 0.995) or (
                abs(float(last_prior["low"]) - ema50_val) / max(ema50_val, 1.0) <= 0.02 and float(last_prior["close"]) >= ema50_val * 0.995
            ):
                reasons.append("📈 20/50 EMA Support Bounce")
                codes.add("CHT_EMA_SUP")
                cht_points += 35.0
        else:
            if (abs(float(last_prior["high"]) - ema20_val) / max(ema20_val, 1.0) <= 0.02 and float(last_prior["close"]) <= ema20_val * 1.005) or (
                abs(float(last_prior["high"]) - ema50_val) / max(ema50_val, 1.0) <= 0.02 and float(last_prior["close"]) <= ema50_val * 1.005
            ):
                reasons.append("📉 20/50 EMA Resistance Rejection")
                codes.add("CHT_EMA_RES")
                cht_points += 35.0

        if not reasons:
            if bias == "Bullish":
                reasons.append(f"📊 {eff_lb}D रेंज हाय (₹{round(w_high, 2)}) ब्रेकआउट")
                codes.add("CHT_RANGE_BO")
            else:
                reasons.append(f"📊 {eff_lb}D रेंज लो (₹{round(w_low, 2)}) ब्रेकडाऊन")
                codes.add("CHT_RANGE_BD")
            cht_points += 30.0

        cht_fit = round(min(100.0, cht_points if cht_points > 0 else 20.0), 1)

    overall_fit = round(
        (mom_fit * 0.25) + (sm_fit * 0.25) + (cdl_fit * 0.15) + (cht_fit * 0.20) + (vol_fit * 0.15),
        1,
    )

    param_summary = (
        f"Move(2-10%): {mom_fit}% | SMC: {sm_fit}% | Candle: {cdl_fit}% | Chart: {cht_fit}% | Vol: {vol_fit}%"
    )

    return {
        "Momentum_Fit_%": mom_fit,
        "Smart_Money_Fit_%": sm_fit,
        "Candlestick_Fit_%": cdl_fit,
        "Chart_Pattern_Fit_%": cht_fit,
        "Volume_Fit_%": vol_fit,
        "Overall_Fit_%": overall_fit,
        "reasons": reasons,
        "codes": codes,
        "param_summary": param_summary,
    }


def _evaluate_today_forming_setups(df_d, lookback_days=14, min_pct=2.0, max_pct=10.0):
    """
    Evaluates a stock's CURRENT daily chart (including today's latest candle) to see if the same
    Smart Money, Candlestick, and Chart Pattern footprints are forming RIGHT NOW for Tomorrow's move,
    and returns per-parameter fit % breakdown.
    """
    if df_d is None or df_d.empty or len(df_d) < 7:
        return None

    df_shifted = df_d.copy().reset_index(drop=True)
    dummy_row = df_shifted.iloc[[-1]].copy()
    df_eval = pd.concat([df_shifted, dummy_row], ignore_index=True)

    bull_fit = _compute_parameter_fit_breakdown(df_eval, lookback_days=lookback_days, bias="Bullish", min_pct=min_pct, max_pct=max_pct)
    bear_fit = _compute_parameter_fit_breakdown(df_eval, lookback_days=lookback_days, bias="Bearish", min_pct=min_pct, max_pct=max_pct)

    real_bull_codes = {c for c in bull_fit["codes"] if not c.startswith("CHT_RANGE_")}
    real_bear_codes = {c for c in bear_fit["codes"] if not c.startswith("CHT_RANGE_")}

    if not real_bull_codes and not real_bear_codes:
        return None

    c_today = df_shifted.iloc[-1]
    c_prev = df_shifted.iloc[-2]
    cl_td = float(c_today["close"])
    cl_pr = float(c_prev["close"])
    day_chg = round(((cl_td - cl_pr) / cl_pr) * 100.0, 2) if cl_pr > 0 else 0.0

    if len(real_bull_codes) >= len(real_bear_codes) and bull_fit["Overall_Fit_%"] >= bear_fit["Overall_Fit_%"] and real_bull_codes:
        return {
            "Expected_Move": "🟢 Tomorrow Bullish Watch",
            "Setup_Score": bull_fit["Overall_Fit_%"],
            "LTP": round(cl_td, 2),
            "Today_Chg_%": day_chg,
            "Codes": real_bull_codes,
            "Reasons": " | ".join(bull_fit["reasons"][:3]),
            "fit": bull_fit,
        }
    elif real_bear_codes:
        return {
            "Expected_Move": "🔴 Tomorrow Bearish Watch",
            "Setup_Score": bear_fit["Overall_Fit_%"],
            "LTP": round(cl_td, 2),
            "Today_Chg_%": day_chg,
            "Codes": real_bear_codes,
            "Reasons": " | ".join(bear_fit["reasons"][:3]),
            "fit": bear_fit,
        }
    return None


def _backtest_single_stock_worker(item, params):
    fyers_symbol, short_name, sector, src_tag = item
    fyers = fyersModel.FyersModel(client_id=params["cid"], is_async=False, token=params["token"], log_path="")
    lookback_days = params["lookback_days"]
    target_date_str = params.get("target_date_str", "")
    min_mv = float(params.get("min_move_pct", 2.0))
    max_mv = float(params.get("max_move_pct", 10.0))

    out = {
        "short_name": short_name,
        "src_tag": src_tag,
        "sector": sector,
        "fetched": False,
        "date_matched": False,
        "intraday_mover": None,
        "tomorrow_candidate": None,
        "error": None,
    }

    try:
        end_dt_param = None
        if target_date_str:
            try:
                parsed_d = datetime.strptime(target_date_str, "%Y-%m-%d").replace(tzinfo=IST)
                end_dt_param = parsed_d + timedelta(days=1)
            except Exception:
                end_dt_param = None

        df_d = get_candles(fyers, fyers_symbol, "D", 65, end_dt=end_dt_param)
        data_source_lbl = "Fyers"
        if df_d.empty:
            # Capture Fyers diagnostic message and automatically fall back to NSE historical daily data
            try:
                end_d_dbg = end_dt_param if end_dt_param is not None else datetime.now(IST)
                start_d_dbg = end_d_dbg - timedelta(days=65)
                raw_resp = fyers.history(data={
                    "symbol": fyers_symbol,
                    "resolution": "D",
                    "date_format": "1",
                    "range_from": start_d_dbg.strftime("%Y-%m-%d"),
                    "range_to": end_d_dbg.strftime("%Y-%m-%d"),
                    "cont_flag": "1",
                })
                out["error"] = f"{fyers_symbol} -> {raw_resp}"
            except Exception as dbg_e:
                out["error"] = f"{fyers_symbol} -> {dbg_e}"

            df_d = _fetch_nse_daily_candles_fallback(short_name, days_back=65, end_dt=end_dt_param)
            if df_d.empty:
                return out
            data_source_lbl = "NSE Fallback"

        df_d = df_d.sort_values("datetime").drop_duplicates(subset=["datetime"]).reset_index(drop=True)
        out["fetched"] = True

        if target_date_str:
            df_d_filtered = df_d[df_d["datetime"].dt.strftime("%Y-%m-%d") <= target_date_str].reset_index(drop=True)
            if df_d_filtered.empty:
                return out
            df_d = df_d_filtered
            if df_d["datetime"].dt.strftime("%Y-%m-%d").iloc[-1] == target_date_str:
                out["date_matched"] = True

        if len(df_d) < 3:
            return out

        c_today = df_d.iloc[-1]
        c_yest = df_d.iloc[-2]
        prev_close = float(c_yest["close"])
        today_open = float(c_today["open"])
        today_high = float(c_today["high"])
        today_low = float(c_today["low"])
        today_close = float(c_today["close"])
        today_vol = float(c_today["volume"])

        if prev_close <= 0:
            return out

        avg_vol_20 = float(df_d["volume"].iloc[-21:-1].mean()) if len(df_d) >= 21 else float(df_d["volume"].iloc[:-1].mean())
        vol_mult = round(today_vol / avg_vol_20, 2) if avg_vol_20 > 0 else 1.0

        day_chg_pct = ((today_close - prev_close) / prev_close) * 100.0
        intraday_body_pct = ((today_close - today_open) / today_open) * 100.0 if today_open > 0 else 0.0
        intraday_range_pct = ((today_high - today_low) / today_low) * 100.0 if today_low > 0 else 0.0

        tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
        date_lbl = c_today["datetime"].strftime("%d-%b-%Y")

        # Check 2% to 10% move band (Day Chg % or Intraday Body %)
        abs_day = abs(day_chg_pct)
        abs_body = abs(intraday_body_pct)
        in_bull_band = (min_mv <= day_chg_pct <= max_mv) or (min_mv <= intraday_body_pct <= max_mv)
        in_bear_band = (-max_mv <= day_chg_pct <= -min_mv) or (-max_mv <= intraday_body_pct <= -min_mv)

        if in_bull_band and in_bear_band:
            if intraday_body_pct >= 0:
                in_bear_band = False
            else:
                in_bull_band = False

        if in_bull_band or in_bear_band:
            m_bias = "Bullish" if in_bull_band else "Bearish"
            fit_5d = _compute_parameter_fit_breakdown(df_d, lookback_days=5, bias=m_bias, min_pct=min_mv, max_pct=max_mv)
            fit_14d = _compute_parameter_fit_breakdown(df_d, lookback_days=14, bias=m_bias, min_pct=min_mv, max_pct=max_mv)
            active_fit = fit_5d if lookback_days == 5 else fit_14d

            active_codes = fit_5d["codes"] | fit_14d["codes"]
            mover_strength = round(
                max(abs_day, abs_body) * 10.0 + active_fit["Overall_Fit_%"] * 0.8 + vol_mult * 8.0,
                1,
            )

            out["intraday_mover"] = {
                "Mover_Score": mover_strength,
                "Direction": "🟢 Top Gainer" if m_bias == "Bullish" else "🔴 Top Loser",
                "Bias": m_bias,
                "Date": date_lbl,
                "Stock": short_name,
                "Group": src_tag,
                "Data_Src": data_source_lbl,
                "Sector": sector,
                "Open": round(today_open, 2),
                "Close_LTP": round(today_close, 2),
                "Day_Chg_%": round(day_chg_pct, 2),
                "Intraday_Body_%": round(intraday_body_pct, 2),
                "Range_%": round(intraday_range_pct, 2),
                "Vol_x": vol_mult,
                "Overall_Fit_%": f"{active_fit['Overall_Fit_%']}%",
                "Momentum(2-10%)_%": f"{active_fit['Momentum_Fit_%']}%",
                "Smart_Money_%": f"{active_fit['Smart_Money_Fit_%']}%",
                "Candlestick_%": f"{active_fit['Candlestick_Fit_%']}%",
                "Chart_Pattern_%": f"{active_fit['Chart_Pattern_Fit_%']}%",
                "Volume_Surge_%": f"{active_fit['Volume_Fit_%']}%",
                "5D_Triggers": " | ".join(fit_5d["reasons"]),
                "14D_Triggers": " | ".join(fit_14d["reasons"]),
                "Primary_Reasons": " | ".join(active_fit["reasons"]),
                "Signature_Codes": list(active_codes),
                "Chart": tv_url,
            }

        # Evaluate Tomorrow Watchlist candidate on these analyzed stocks
        tmrw_eval = _evaluate_today_forming_setups(df_d, lookback_days=lookback_days, min_pct=min_mv, max_pct=max_mv)
        if tmrw_eval:
            t_fit = tmrw_eval["fit"]
            out["tomorrow_candidate"] = {
                "Setup_Score": tmrw_eval["Setup_Score"],
                "Expected_Move": tmrw_eval["Expected_Move"],
                "Stock": short_name,
                "Group": src_tag,
                "Data_Src": data_source_lbl,
                "Sector": sector,
                "LTP": tmrw_eval["LTP"],
                "Today_Chg_%": tmrw_eval["Today_Chg_%"],
                "Vol_x": vol_mult,
                "Smart_Money_%": f"{t_fit['Smart_Money_Fit_%']}%",
                "Candlestick_%": f"{t_fit['Candlestick_Fit_%']}%",
                "Chart_Pattern_%": f"{t_fit['Chart_Pattern_Fit_%']}%",
                "Volume_Surge_%": f"{t_fit['Volume_Fit_%']}%",
                "Active_Patterns_&_SMC": tmrw_eval["Reasons"],
                "Signature_Codes": list(tmrw_eval["Codes"]),
                "Chart": tv_url,
            }

    except Exception as e:
        out["error"] = f"{short_name}: {e}"

    return out



# ==============================================================================
# SMART MONEY FLOW (SMF) + MTF ORDER BLOCK & BR BREAKOUT (VIDEO APPROXIMATION)
# ==============================================================================
def compute_smf_mtf_signals(
    df_5m: pd.DataFrame,
    df_1d: pd.DataFrame,
    ema_fast: int = 20,
    ema_slow: int = 50,
    lookback: int = 20,
    vol_mult: float = 1.5,
) -> pd.DataFrame:
    """
    व्हिडिओमधील Smart Money Flow (Trend Ribbon) + 1D Order Block (Prev Day Low Ref)
    + Breakout (BR) + Volume Spike लॉजिकचे अंदाजित (approximation) रूपांतर.
    """
    if df_5m is None or df_5m.empty or df_1d is None or df_1d.empty:
        return pd.DataFrame()
    d5 = df_5m.copy().sort_values("datetime").reset_index(drop=True)
    d1 = df_1d.copy().sort_values("datetime").reset_index(drop=True)

    # Trend Ribbon (Smart Money Flow proxy)
    d5["ema_fast"] = d5["close"].ewm(span=ema_fast, adjust=False).mean()
    d5["ema_slow"] = d5["close"].ewm(span=ema_slow, adjust=False).mean()
    d5["bull_ribbon"] = d5["ema_fast"] > d5["ema_slow"]

    # Breakout (BR) + Volume Spike
    d5["prev_high"] = d5["high"].shift(1).rolling(lookback).max()
    d5["vol_sma20"] = d5["volume"].rolling(20).mean()
    d5["vol_ratio"] = (d5["volume"] / d5["vol_sma20"].replace(0, float("nan"))).fillna(1.0)
    d5["vol_spike"] = d5["vol_ratio"] > vol_mult

    # 1D Previous Low (MTF Demand / Order Block reference)
    d1["date"] = pd.to_datetime(d1["datetime"]).dt.date
    d1["prev_d_low"] = d1["low"].shift(1)
    d5["date"] = pd.to_datetime(d5["datetime"]).dt.date
    d5 = d5.merge(d1[["date", "prev_d_low"]], on="date", how="left")
    d5["prev_d_low"] = d5["prev_d_low"].ffill()

    # Screener / Signal flags
    d5["near_1d_ob"] = (
        d5["prev_d_low"].notna()
        & (d5["low"] <= d5["prev_d_low"] * 1.01)
        & (d5["close"] >= d5["prev_d_low"])
    )
    d5["br_signal"] = (d5["close"] > d5["prev_high"]) & d5["bull_ribbon"] & d5["vol_spike"]
    d5["screener_pass"] = d5["br_signal"] | (d5["bull_ribbon"] & d5["near_1d_ob"] & d5["vol_spike"])
    return d5


# ==============================================================================
# BOTTOM ENTRY (PRE-BULLISH) + EXACT EXIT + INVESTMENT (SWING) SEPARATE ENGINES
# ==============================================================================
def compute_bottom_entry_and_exits(df_daily, df_5m=None, current_price=0.0):
    """
    Calculates exact Bottom Entry Zone, Stop Loss (SL), and multiple Exit Targets (T1, T2, T3)
    using Pivot Points, PDH/PDL, VWAP/EMA, and Swing Structure.
    """
    if current_price <= 0:
        return None
    if df_daily is None or df_daily.empty or len(df_daily) < 5:
        return {
            "Bottom_Entry_Zone": f"₹{round(current_price * 0.992, 2)} – ₹{round(current_price, 2)}",
            "Stop_Loss": round(current_price * 0.985, 2),
            "Exit_T1": round(current_price * 1.015, 2),
            "Exit_T2": round(current_price * 1.03, 2),
            "Exit_T3": round(current_price * 1.05, 2),
            "RR_Ratio": "1 : 2.0",
        }

    prev_d = df_daily.iloc[-2]
    yh, yl, yc = float(prev_d["high"]), float(prev_d["low"]), float(prev_d["close"])
    pp = (yh + yl + yc) / 3.0
    r1 = 2 * pp - yl
    s1 = 2 * pp - yh
    r2 = pp + (yh - yl)
    r3 = yh + 2 * (pp - yl)

    # Bottom Entry reference
    if df_5m is not None and not df_5m.empty and len(df_5m) >= 6:
        recent_5m = df_5m.iloc[-6:]
        base_low = float(recent_5m["low"].min())
        base_high = float(recent_5m["high"].max())
        entry_low = round(min(base_low, current_price * 0.997), 2)
        entry_high = round(min(current_price, base_high), 2)
        sl = round(base_low * 0.996, 2)
    else:
        entry_low = round(max(yl, current_price * 0.985), 2)
        entry_high = round(current_price, 2)
        sl = round(min(yl, entry_low) * 0.992, 2)

    if sl >= current_price:
        sl = round(current_price * 0.985, 2)
    risk = max(current_price - sl, current_price * 0.005)

    # Resistance-based Exit Targets above current price
    res_candidates = sorted({round(v, 2) for v in [yh, r1, r2, r3] if v > current_price * 1.005})
    t1 = res_candidates[0] if len(res_candidates) >= 1 else round(current_price + risk * 1.5, 2)
    t2 = res_candidates[1] if len(res_candidates) >= 2 else round(current_price + risk * 2.5, 2)
    t3 = res_candidates[2] if len(res_candidates) >= 3 else round(current_price + risk * 3.5, 2)

    reward = max(t2 - current_price, t1 - current_price)
    rr = round(reward / risk, 1) if risk > 0 else 2.0

    return {
        "Bottom_Entry_Zone": f"₹{entry_low} – ₹{entry_high}",
        "Stop_Loss": sl,
        "Exit_T1": t1,
        "Exit_T2": t2,
        "Exit_T3": t3,
        "RR_Ratio": f"1 : {rr}",
    }


def detect_intraday_bottom_entry_strict(
    df_daily,
    df_5m,
    max_open_gap_pct=1.0,
    max_already_moved_pct=1.8,
    min_rvol=1.4,
    max_range_pct=0.9,
    min_rsi=52.0,
    max_rsi=68.0,
):
    """
    Strictly detects BOTTOM-ENTRY Pre-Bullish setups (False-Signal Filtered):
    - Stock is NOT extended (Open gap <= 1%, current move <= 1.8%)
    - Tight Base / Low Volatility Compression (Range <= 0.9%)
    - Above VWAP, 9 EMA, and 20 EMA
    - Healthy RSI (52 to 68) - avoids overbought chasing
    - High Volume Surge (RVOL >= 1.4x)
    - Returns exact Bottom Entry Zone, Stop Loss, and Exit Targets (T1, T2, T3)
    """
    if df_daily is None or df_daily.empty or len(df_daily) < 5:
        return None
    if df_5m is None or df_5m.empty or len(df_5m) < 12:
        return None

    df_c = df_5m.copy()
    df_c["EMA_9"] = df_c["close"].ewm(span=9, adjust=False).mean()
    df_c["EMA_20"] = df_c["close"].ewm(span=20, adjust=False).mean()
    df_c["RSI_5m"] = compute_rsi(df_c["close"], 14)

    last_date = df_c["datetime"].dt.date.iloc[-1]
    day_df = df_c[df_c["datetime"].dt.date == last_date].reset_index(drop=True)
    if len(day_df) < 4:
        return None

    prev_d = df_daily[df_daily["datetime"].dt.date < last_date]
    if prev_d.empty:
        prev_d = df_daily.iloc[:-1]
    if prev_d.empty:
        return None

    prev_close = float(prev_d["close"].iloc[-1])
    if prev_close <= 0:
        return None

    today_open = float(day_df["open"].iloc[0])
    open_gap_pct = ((today_open - prev_close) / prev_close) * 100.0
    if abs(open_gap_pct) > max_open_gap_pct:
        return None

    cur = day_df.iloc[-1]
    ltp = float(cur["close"])
    cur_open = float(cur["open"])
    cur_high = float(cur["high"])
    cur_low = float(cur["low"])
    now_chg_pct = ((ltp - prev_close) / prev_close) * 100.0

    # Strict anti-chase filter: reject if stock already ran up too much
    if abs(now_chg_pct) > max_already_moved_pct or now_chg_pct < -0.5:
        return None

    # VWAP calculation
    tp = (day_df["high"] + day_df["low"] + day_df["close"]) / 3.0
    cum_vol = day_df["volume"].cumsum().replace(0, float("nan"))
    day_df["VWAP"] = ((tp * day_df["volume"]).cumsum() / cum_vol).fillna(day_df["close"])
    vwap_now = float(day_df["VWAP"].iloc[-1])
    ema9_now = float(cur["EMA_9"])
    ema20_now = float(cur["EMA_20"])
    rsi_now = float(cur["RSI_5m"])

    # Strict Trend Alignment (Above VWAP & 9/20 EMA)
    if not (ltp >= vwap_now and ltp >= ema9_now * 0.999 and ema9_now >= ema20_now * 0.998):
        return None

    # Strict RSI Bottom/Launch zone (not overbought)
    if not (min_rsi <= rsi_now <= max_rsi):
        return None

    # False-signal filter: candle must close strong (green / upper half)
    c_rng = cur_high - cur_low
    if c_rng <= 0:
        return None
    close_pos = (ltp - cur_low) / c_rng
    if ltp < cur_open or close_pos < 0.55:
        return None

    # Relative Volume check
    hist_w = df_c.iloc[-16:-1]
    avg_vol = float(hist_w["volume"].mean()) if not hist_w.empty else 0.0
    rvol = round(float(cur["volume"]) / avg_vol, 2) if avg_vol > 0 else 1.0
    if rvol < min_rvol:
        return None

    # Tight Base / Compression Check
    recent_b = day_df.iloc[-6:] if len(day_df) >= 6 else day_df
    b_high = float(recent_b["high"].max())
    b_low = float(recent_b["low"].min())
    range_pct = ((b_high - b_low) / b_low) * 100.0 if b_low > 0 else 99.0
    if range_pct > max_range_pct:
        return None

    # Confidence Score (Anti-False Signal Score)
    score = 50.0
    if rvol >= 2.0:
        score += 20.0
    elif rvol >= 1.5:
        score += 12.0
    if range_pct <= 0.5:
        score += 15.0
    elif range_pct <= 0.75:
        score += 10.0
    if 55.0 <= rsi_now <= 64.0:
        score += 10.0
    if close_pos >= 0.75:
        score += 5.0
    confidence = round(min(98.0, score), 1)

    if confidence < 65.0:
        return None

    levels = compute_bottom_entry_and_exits(df_daily, df_5m=day_df, current_price=ltp)
    return {
        "Signal": "🟢 STRONG BOTTOM ENTRY",
        "Confidence_%": confidence,
        "Time": cur["datetime"].strftime("%H:%M"),
        "LTP": round(ltp, 2),
        "Bottom_Entry_Zone": levels["Bottom_Entry_Zone"],
        "Stop_Loss": levels["Stop_Loss"],
        "Exit_T1": levels["Exit_T1"],
        "Exit_T2": levels["Exit_T2"],
        "Exit_T3": levels["Exit_T3"],
        "RR_Ratio": levels["RR_Ratio"],
        "VWAP": round(vwap_now, 2),
        "RVOL": rvol,
        "Range_%": round(range_pct, 2),
        "RSI_5m": round(rsi_now, 1),
        "Now_Chg_%": round(now_chg_pct, 2),
        "Setup": f"Tight Base ({round(range_pct, 2)}%) | Vol {rvol}x | RSI {round(rsi_now, 1)} | Above VWAP & 9/20 EMA",
    }


def detect_investment_bullish_setup(df_daily, min_vol_ratio=1.1, max_rsi=68.0):
    """
    Dedicated multi-day / Investment stock finder (Strict False-Signal Filtering):
    - Daily timeframe ONLY (zero intraday noise)
    - Stage 2 Uptrend or Healthy Base Accumulation (Close > 50 EMA and 20 EMA > 50 EMA)
    - Pullback to 20 EMA / 50 EMA OR Tight Base Breakout
    - Rising Volume Confirmation (Vol >= min_vol_ratio * 20D avg)
    - Healthy RSI (45 to 68)
    - Exact Accumulation/Entry Zone, Stop Loss, and Multi-day Exit Targets
    """
    if df_daily is None or df_daily.empty or len(df_daily) < 55:
        return None

    df = df_daily.copy().reset_index(drop=True)
    df["EMA_20"] = df["close"].ewm(span=20, adjust=False).mean()
    df["EMA_50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["EMA_200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["VOL_SMA_20"] = df["volume"].rolling(20).mean()
    df["RSI_14"] = compute_rsi(df["close"], 14)

    c_td = df.iloc[-1]
    c_prev = df.iloc[-2]
    cl_td = float(c_td["close"])
    o_td = float(c_td["open"])
    h_td = float(c_td["high"])
    l_td = float(c_td["low"])
    cl_prev = float(c_prev["close"])

    if cl_td <= 0 or cl_prev <= 0:
        return None

    ema20 = float(c_td["EMA_20"])
    ema50 = float(c_td["EMA_50"])
    ema200 = float(c_td["EMA_200"])
    rsi_14 = float(c_td["RSI_14"])
    vol_sma20 = float(c_td["VOL_SMA_20"]) if pd.notna(c_td["VOL_SMA_20"]) else 0.0
    vol_td = float(c_td["volume"])
    vol_ratio = round(vol_td / vol_sma20, 2) if vol_sma20 > 0 else 1.0

    # Strict trend filter: reject downtrend stocks
    if cl_td < ema50 or ema20 < ema50 * 0.99:
        return None

    # Healthy RSI zone for investment entry
    if not (45.0 <= rsi_14 <= max_rsi):
        return None

    # Volume confirmation (filter out weak false breakouts)
    if vol_ratio < min_vol_ratio:
        return None

    # Green / Strong close candle check
    c_rng = h_td - l_td
    if c_rng <= 0:
        return None
    close_pos = (cl_td - l_td) / c_rng
    if cl_td <= o_td or close_pos < 0.55:
        return None

    # Check Base Consolidation (10-day range <= 10%) or 20/50 EMA Pullback Bounce
    recent_10 = df.iloc[-11:-1]
    r10_high = float(recent_10["high"].max())
    r10_low = float(recent_10["low"].min())
    r10_pct = ((r10_high - r10_low) / r10_low) * 100.0 if r10_low > 0 else 99.0

    near_ema20 = abs(l_td - ema20) / max(ema20, 1.0) <= 0.025 and cl_td >= ema20
    near_ema50 = abs(l_td - ema50) / max(ema50, 1.0) <= 0.025 and cl_td >= ema50
    is_tight_base = r10_pct <= 9.5 and cl_td >= r10_high * 0.985

    if not (near_ema20 or near_ema50 or is_tight_base):
        return None

    # Calculate Investment Score (False-signal filter)
    score = 50.0
    reasons = []
    if cl_td > ema200 and len(df) >= 150:
        score += 15.0
        reasons.append("Above 200 EMA")
    if is_tight_base:
        score += 18.0
        reasons.append(f"Tight Base ({round(r10_pct, 1)}%)")
    if near_ema20:
        score += 12.0
        reasons.append("20 EMA Bounce")
    elif near_ema50:
        score += 12.0
        reasons.append("50 EMA Bounce")
    if vol_ratio >= 1.5:
        score += 15.0
    elif vol_ratio >= 1.2:
        score += 8.0

    inv_score = round(min(98.0, score), 1)
    if inv_score < 65.0:
        return None

    # Exact Accumulation Entry Zone, SL, and Multi-day Exit Targets
    entry_low = round(min(l_td, ema20) if near_ema20 else cl_td * 0.985, 2)
    entry_high = round(cl_td * 1.005, 2)
    sl = round(min(l_td, ema50) * 0.985, 2)
    if sl >= cl_td:
        sl = round(cl_td * 0.95, 2)

    risk = max(cl_td - sl, cl_td * 0.03)
    t1 = round(cl_td + risk * 1.5, 2)
    t2 = round(cl_td + risk * 2.5, 2)
    t3 = round(cl_td + risk * 4.0, 2)

    return {
        "Signal": "💎 STRONG INVESTMENT",
        "Score_%": inv_score,
        "Close": round(cl_td, 2),
        "Entry_Zone": f"₹{entry_low} – ₹{entry_high}",
        "Stop_Loss": sl,
        "Target_1": t1,
        "Target_2": t2,
        "Target_3": t3,
        "Day_Chg_%": round(((cl_td - cl_prev) / cl_prev) * 100.0, 2),
        "Vol_x": vol_ratio,
        "RSI_1D": round(rsi_14, 1),
        "Setup": " | ".join(reasons) + f" | Vol {vol_ratio}x | RSI {round(rsi_14, 1)}",
    }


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
            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""), store.get("ntfy_topic", ""),
            store.get("bg_worker_enabled", True), store.get("bg_scan_full_day", True)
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
                        save_store(
                            client_id, secret_key, redirect_uri, new_token, today_str,
                            store.get("telegram_bot_token", ""), store.get("telegram_chat_id", ""), store.get("ntfy_topic", ""),
                            store.get("bg_worker_enabled", True), store.get("bg_scan_full_day", True)
                        )
                        st.success("🎉 Access Token यशस्वीरित्या तयार होऊन सेव्ह झाला आहे!")
                        st.rerun()
                    else:
                        st.error(f"टोकन मिळाला नाही. Fyers प्रतिसाद: {res}")
        except Exception as e:
            st.error(f"लॉगिन लिंक तयार करताना एरर: {e}")
    else:
        st.info("लॉगिन लिंक दिसण्यासाठी वर तुमचा Client ID आणि Secret Key टाका.")


with st.expander("📲 Background Mobile & Telegram Notification Settings (स्क्रीन बंद असतानाही अलर्ट)", expanded=False):
    st.caption(
        "तुम्ही अ‍ॅप बंद केले किंवा मोबाईलची स्क्रीन लॉक असली तरी सर्व्हरवरील बॅकग्राउंड वर्कर: "
        "• सकाळी ९:१५ ते ९:४५ पर्यंत **Intraday** (Smart Money Pre-Move, <=1% Open) स्टॉक्स पाठवेल. "
        "• दुपारी ३:०० ते ३:२५ पर्यंत **Swing Trade** (1D Bullish Pattern High वर Close + Pullback) स्टॉक्स पाठवेल."
    )
    tg_token_in = st.text_input("Telegram Bot Token", value=store.get("telegram_bot_token", ""), type="password")
    tg_chat_in = st.text_input("Telegram Chat ID", value=store.get("telegram_chat_id", ""))
    ntfy_topic_in = st.text_input("Mobile Notification Topic (ntfy.sh topic name, उदा. bharat-market-nitin)", value=store.get("ntfy_topic", ""))
    bg_worker_in = st.checkbox("🤖 सर्व्हर बॅकग्राउंड ऑटो-स्कॅनर चालू ठेवा (Screen Off / App Closed असतानाही)", value=bool(store.get("bg_worker_enabled", True)))
    bg_fullday_in = st.checkbox("🕒 इंडेक्स अलर्ट्ससाठी संपूर्ण मार्केट वेळेत (9:15 AM ते 3:30 PM) स्कॅन चालू ठेवा", value=bool(store.get("bg_scan_full_day", True)))

    col_n_btn1, col_n_btn2 = st.columns(2)
    with col_n_btn1:
        if st.button("💾 Notification सेटिंग्ज सेव्ह करा"):
            save_store(
                store["client_id"], store["secret_key"], store["redirect_uri"],
                store["access_token"], store["token_date"],
                tg_token_in, tg_chat_in, ntfy_topic_in,
                bg_worker_in, bg_fullday_in
            )
            st.success("Notification सेटिंग्ज सेव्ह झाली!")
            st.rerun()
    with col_n_btn2:
        if st.button("🔔 Test Notification पाठवा"):
            ok_tg, msg_tg = send_telegram_alert(tg_token_in, tg_chat_in, "🔔 <b>Bharat Market</b>: Telegram Background Alert Test यशस्वी!")
            ok_pu, msg_pu = send_mobile_push_alert(ntfy_topic_in, "Bharat Market Alert", "मोबाईल नोटिफिकेशन विंडो टेस्ट यशस्वी!")
            st.info(f"Telegram: {'✅ ' + msg_tg if ok_tg else '⚠️ ' + msg_tg} | Mobile Push: {'✅ ' + msg_pu if ok_pu else '⚠️ ' + msg_pu}")


fno_list = load_stock_universe("fno_stocks.csv")
n500_csv = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
n500_list = load_stock_universe(n500_csv)
merged_unique_list = build_deduplicated_combined_universe(fno_list, n500_list)

start_persistent_bg_worker(tuple(merged_unique_list))
cur_alert_st = load_alert_state()
last_bg_info = cur_alert_st.get("last_bg_run") or "प्रतीक्षेत (सकाळी 9:15–9:45 Intraday व दुपारी 3:00–3:25 Swing Trade)"
st.caption(
    f"F&O: {len(fno_list)} | Nifty 500: {len(n500_list)} | एकत्रित युनिक स्टॉक्स (डबल नावे वगळून): {len(merged_unique_list)}  \n"
    f"🤖 Background Worker स्थिती: **{'सक्रिय (Screen Off मध्येही चालू)' if store.get('bg_worker_enabled', True) else 'बंद'}** | शेवटचा बॅकग्राउंड स्कॅन: **{last_bg_info}**"
)

TAB_OPTIONS = [
    "1️⃣ Nifty & BankNifty (15m OI + Level & Pattern Alerts)",
    "2️⃣ Intraday Backtesting & Next-Day Watchlist (5D / 14D Root Cause)",
    "3️⃣ Sectorial Institutional Flow (Post-15m Strong Sectors & Stocks)",
    "4️⃣ Intraday Bottom-Entry Screener (Strong Pre-Bullish + Entry/Exit)",
    "5️⃣ Investment & Swing Stocks (Multi-Day Bullish + Zero Intraday Mix)",
    "6️⃣ Next-Day High-Impact Stock News (Mon–Sun)",
]

selected_tab = st.radio(
    "विभाग निवडा (Select Tab):",
    TAB_OPTIONS,
    index=0,
    label_visibility="collapsed",
    key="main_vertical_tab_nav",
)

# ==============================================================================
# TAB 1: NIFTY, BANKNIFTY, SENSEX - OI S&R + PREV DAY OHLC / MAJOR LEVEL ALERTS
# ==============================================================================
if selected_tab == TAB_OPTIONS[0]:
    st.subheader("📈 Nifty 50 & BankNifty — 15 मिनिट OI Support/Resistance व Level Breakout/Pattern Alerts")
    st.caption(
        "फक्त पूर्ण बंद झालेल्या (Closed) 5m कॅन्डलवर मागील दिवसांचे OHLC व Major Levels (Pivot, R1/S1, OI S&R, Round Levels) "
        "तपासले जातात."
    )

    col_oi1, col_oi2, col_oi3 = st.columns([2, 1, 1])
    with col_oi1:
        auto_refresh_15m = st.toggle("🔄 दर १५ मिनिटांनी इंडेक्स लेव्हल व पॅटर्न ऑटो-स्कॅन सुरू ठेवा", value=False)
    with col_oi2:
        strike_depth = st.selectbox("Strikes Range (±)", [8, 10, 12, 15], index=2)
    with col_oi3:
        manual_oi_refresh = st.button("⚡ आताच अपडेट व चेक करा", use_container_width=True)

    lvl_c1, lvl_c2, lvl_c3 = st.columns(3)
    with lvl_c1:
        idx_lookback_days = st.slider("मागील किती दिवसांचे OHLC लेव्हल्स तपासायचे?", 1, 10, 5, 1)
    with lvl_c2:
        idx_level_tol_pct = st.slider("लेव्हल जवळील अंतर मर्यादा (%)", 0.05, 0.50, 0.12, 0.01)
    with lvl_c3:
        send_idx_push = st.checkbox("📲 इंडेक्स लेव्हल/पॅटर्न अलर्ट Telegram + Mobile वर पाठवा", value=True)

    @st.fragment(run_every=900 if auto_refresh_15m else None)
    def render_indices_oi_dashboard():
        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()
        tg_tok_i = current_store.get("telegram_bot_token", "").strip()
        tg_cid_i = current_store.get("telegram_chat_id", "").strip()
        ntfy_i = current_store.get("ntfy_topic", "").strip()
        now_label = datetime.now(IST).strftime("%d-%b-%Y %I:%M:%S %p IST")

        if not active_token or not active_cid:
            st.warning("⚠️ Live डेटा मिळवण्यासाठी कृपया वर जाऊन Fyers Access Token जनरेट करा.")
            return

        st.info(f"🕒 शेवटचा अपडेट: **{now_label}** (फक्त Closed 5m Candle वर आधारित)")
        fyers_oi = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")

        indices_config = [
            ("NIFTY 50", "NSE:NIFTY50-INDEX", 100),
            ("BANKNIFTY", "NSE:NIFTYBANK-INDEX", 500),
        ]

        cols = st.columns(2)
        detailed_tables = {}
        all_index_events = []

        alert_st = load_alert_state()
        sent_set_i = set(alert_st.get("sent_keys", []))
        idx_alerts_sent = 0

        for idx_i, (label, sym, r_step) in enumerate(indices_config):
            with cols[idx_i]:
                st.markdown(f"### {label}")
                summary, err = fetch_index_oi_sr(fyers_oi, sym, strike_count=strike_depth)
                if err:
                    st.error(f"{label}: {err}")
                else:
                    st.metric(label="Spot LTP", value=f"{summary['spot']:,.2f}", delta=summary["trend"])
                    res_msg = (
                        f"🔴 **Resistance 1:** {int(summary['resistance_1']):,}  \n"
                        f"(CE Chg OI: {summary['res1_chg_oi']:+,} | R2: {int(summary['resistance_2']):,})"
                    )
                    sup_msg = (
                        f"🟢 **Support 1:** {int(summary['support_1']):,}  \n"
                        f"(PE Chg OI: {summary['sup1_chg_oi']:+,} | S2: {int(summary['support_2']):,})"
                    )
                    st.error(res_msg)
                    st.success(sup_msg)
                    st.caption(f"Chg OI PCR: **{summary['pcr_chg']}** | Total CE Chg: {summary['total_ce_chg']:+,} | PE Chg: {summary['total_pe_chg']:+,}")
                    detailed_tables[label] = summary["df_oc"]

                ev_list = detect_index_level_events(
                    fyers=fyers_oi,
                    index_label=label,
                    index_symbol=sym,
                    oi_summary=summary,
                    lookback_days=idx_lookback_days,
                    tol_pct=idx_level_tol_pct,
                    round_step=r_step,
                )
                for ev in ev_list:
                    all_index_events.append(ev)
                    if send_idx_push:
                        d_key = f"IDX|{ev['Index']}|{ev['Level_Name']}|{ev['Action_&_Pattern']}|{ev['Time']}"
                        tg_msg = (
                            f"<b>{ev['Signal']} Index Alert: {ev['Index']}</b>\n"
                            f"Spot: <b>{ev['Spot_Close']}</b> | Time: {ev['Time']}\n"
                            f"Level: <b>{ev['Level_Name']}</b> ({ev['Level_Price']})\n"
                            f"Trigger: {ev['Action_&_Pattern']}"
                        )
                        p_title = f"{ev['Signal']} {ev['Index']}: {ev['Level_Name']}"
                        p_body = f"Spot {ev['Spot_Close']} | {ev['Action_&_Pattern']} ({ev['Time']})"
                        a_row = {
                            "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                            "trade_type": "📊 Index",
                            "stock": ev["Index"],
                            "bias": ev["Signal"],
                            "ltp": ev["Spot_Close"],
                            "detail": f"{ev['Level_Name']} ({ev['Level_Price']}) — {ev['Action_&_Pattern']}",
                        }
                        if dispatch_unique_notification(d_key, tg_tok_i, tg_cid_i, ntfy_i, tg_msg, p_title, p_body, a_row, sent_set_i, alert_st):
                            idx_alerts_sent += 1

        alert_st["sent_keys"] = list(sent_set_i)
        save_alert_state(alert_st)

        st.divider()
        st.subheader("🚨 Nifty 50 & BankNifty — Level Support / Breakout / Candlestick Pattern Alerts")
        if idx_alerts_sent > 0:
            st.success(f"📲 {idx_alerts_sent} नवीन इंडेक्स लेव्हल/पॅटर्न अलर्ट Telegram व मोबाईल नोटिफिकेशनवर पाठवले आहेत!")

        if all_index_events:
            df_ev = pd.DataFrame(all_index_events)
            st.success(f"🔔 सध्या {len(df_ev)} लेव्हल/पॅटर्न अलर्ट्स सक्रिय आहेत:")
            st.dataframe(df_ev, use_container_width=True, hide_index=True)
        else:
            st.info("सध्या कोणत्याही इंडेक्समध्ये मागील दिवसाच्या OHLC किंवा Major लेव्हलवर नवीन ब्रेकआउट/सपोर्ट किंवा कॅन्डल पॅटर्न ट्रिगर झालेला नाही.")

        if detailed_tables:
            st.divider()
            st.markdown("#### 📊 Strike-wise Change in OI तक्ता")
            sub_tabs = st.tabs(list(detailed_tables.keys()))
            for s_tab, (label, df_oc) in zip(sub_tabs, detailed_tables.items()):
                with s_tab:
                    st.dataframe(df_oc, use_container_width=True, hide_index=True)

    render_indices_oi_dashboard()

# ==============================================================================
# TAB 2: SECTORIAL INSTITUTIONAL FLOW (POST-15M STRONG SECTORS & STOCKS)
# ==============================================================================
elif selected_tab == TAB_OPTIONS[2]:
    st.subheader("🏦 टॅब ३: Sectorial Institutional Money Flow (पहिल्या १५ मिनिटांनंतरचे Strong Sectors व Stocks)")
    st.caption(
        "दररोज सकाळी ९:१५ ते ९:३० (पहिल्या १५ मिनिटांनंतर) ज्या सेक्टरियल इंडेक्समध्ये मोठे गुंतवणूकदार (Institutional Investors) "
        "जास्त प्रमाणात पैसे टाकत आहेत किंवा विक्री करत आहेत ते सेक्टर रँकनुसार दाखवतो आणि त्या सेक्टर्समधील सर्वात Strong स्टॉक्स शोधतो."
    )

    sec_c1, sec_c2, sec_c3 = st.columns([2, 1, 1])
    with sec_c1:
        sec_flow_filter = st.selectbox(
            "Institutional Flow दिशा निवडा",
            ["दोन्ही (Bullish Inflow & Bearish Outflow)", "फक्त Bullish Inflow (पैसे टाकत असलेले)", "फक्त Bearish Outflow (विक्री असलेले)"],
            key="sec_flow_dir"
        )
    with sec_c2:
        top_n_sectors = st.slider("किती टॉप सेक्टर्सचे स्टॉक्स तपासायचे?", 1, 6, 3, 1, key="top_n_sec")
    with sec_c3:
        sec_auto_refresh = st.toggle("🔄 दर ५ मिनिटांनी सेक्टर फ्लो अपडेट करा", value=False, key="sec_auto_tog")

    run_sec_scan = st.button("🚀 आताच Sectorial Money Flow व Strong Stocks स्कॅन करा", type="primary", use_container_width=True)

    @st.fragment(run_every=300 if sec_auto_refresh else None)
    def render_sectorial_flow_dashboard():
        current_store = load_store()
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not active_token or not active_cid:
            st.warning("⚠️ Sectorial डेटा मिळवण्यासाठी कृपया वर जाऊन Fyers Access Token जनरेट करा.")
            return

        now_ist = datetime.now(IST)
        if now_ist.weekday() < 5 and dt_time(9, 15) <= now_ist.time() < dt_time(9, 30):
            st.info("⏳ सध्या पहिली १५ मिनिटांची (9:15–9:30 AM) कॅन्डल चालू आहे. ९:३० AM नंतर अचूक Institutional Flow दिसेल.")

        fyers_sec = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
        sector_results = []

        for s_cfg in SECTORIAL_INDICES_CONFIG:
            res_s = analyze_sectorial_institutional_flow(fyers_sec, s_cfg, merged_unique_list)
            if res_s:
                if sec_flow_filter.startswith("फक्त Bullish") and not res_s["Flow_Status"].startswith("🟢"):
                    continue
                if sec_flow_filter.startswith("फक्त Bearish") and not res_s["Flow_Status"].startswith("🔴"):
                    continue
                sector_results.append(res_s)

        if not sector_results:
            st.info("सध्या निवडलेल्या निकषानुसार कोणताही सेक्टरियल इंडेक्स डेटा उपलब्ध नाही.")
            return

        sector_results.sort(key=lambda x: x["Money_Flow_Score"], reverse=True)
        df_sectors = pd.DataFrame(sector_results)

        st.markdown("### 📊 सेक्टरियल इंडेक्स रँकिंग (9:30 AM नंतरचा Institutional Money Flow)")
        top_3_cards = sector_results[:3]
        card_cols = st.columns(len(top_3_cards))
        for idx_c, s_item in enumerate(top_3_cards):
            with card_cols[idx_c]:
                st.metric(
                    label=f"#{idx_c + 1} {s_item['Sector']}",
                    value=f"{s_item['Spot']:,.2f} ({s_item['Day_Chg_%']:+}%)",
                    delta=f"Post-9:30: {s_item['Post_930_Chg_%']:+}% | Score: {s_item['Money_Flow_Score']}"
                )
                if s_item["Flow_Status"].startswith("🟢"):
                    st.success(f"{s_item['Flow_Status']} — {s_item['Detail']}")
                elif s_item["Flow_Status"].startswith("🔴"):
                    st.error(f"{s_item['Flow_Status']} — {s_item['Detail']}")
                else:
                    st.info(f"{s_item['Flow_Status']} — {s_item['Detail']}")

        display_cols = [
            "Sector", "Flow_Status", "Money_Flow_Score", "Spot", "Day_Chg_%",
            "Post_930_Chg_%", "First_15m_High", "First_15m_Low", "Detail"
        ]
        st.dataframe(df_sectors[display_cols], use_container_width=True, hide_index=True)

        st.divider()
        st.markdown(f"### 💪 टॉप {top_n_sectors} सेक्टर्समधील सर्वात Strong Stocks (15m Breakout + VWAP + High Volume Pace)")

        active_top_sectors = [
            s for s in sector_results if s["Flow_Status"].startswith(("🟢", "🔴"))
        ][:top_n_sectors]

        if not active_top_sectors:
            active_top_sectors = sector_results[:top_n_sectors]

        for s_item in active_top_sectors:
            bias_dir = "Bearish" if s_item["Flow_Status"].startswith("🔴") else "Bullish"
            badge = "🔴 Bearish Breakdown Stocks" if bias_dir == "Bearish" else "🟢 Bullish Breakout Stocks"
            with st.expander(
                f"{s_item['Flow_Status']} | {s_item['Sector']} (Day: {s_item['Day_Chg_%']:+}%, Post-9:30: {s_item['Post_930_Chg_%']:+}%) — {badge}",
                expanded=True
            ):
                df_strong = scan_strong_stocks_in_sector(
                    fyers=fyers_sec,
                    sector_info=s_item,
                    universe_list=merged_unique_list,
                    flow_bias=bias_dir,
                )
                if not df_strong.empty:
                    st.success(f"✅ {s_item['Sector']} मध्ये {len(df_strong)} Strong स्टॉक्स सापडले (पहिल्या १५ मिनिटांनंतर मजबूत हालचाल व व्हॉल्यूम):")
                    st.dataframe(
                        df_strong,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info(f"सध्या {s_item['Sector']} मध्ये पहिल्या 15m High/Low व VWAP निकष पूर्ण करणारा स्टॉक आढळला नाही.")

    render_sectorial_flow_dashboard()

# ==============================================================================
# TAB 3: COMBINED FnO + NIFTY 500 SCREENER (ISOLATED FRAGMENT - ZERO DIMMING)
# ==============================================================================
elif selected_tab == TAB_OPTIONS[3]:
    @st.fragment
    def render_combined_screener_tab():
        st.subheader("⚡📈 टॅब ४: एकत्रित FnO + Nifty 500 Screener (Intraday Pre-Move + Swing Trade)")
        st.caption(
            "• **Intraday (सकाळी 9:45 पर्यंत):** आधीच मोठी मूव्ह झालेले स्टॉक्स वगळून, कालच्या क्लोजच्या तुलनात **<= 1% ओपन** होऊन "
            "Smart Money Concept (Liquidity Sweep, FVG, Order Block / VWAP Accumulation) नुसार मोठी मूव्ह देऊ शकणारे स्टॉक्स.  \n"
            "• **Swing Trade (दुपारी 3:00 ते 3:25 पर्यंत):** 1D Timeframe वर कोणताही Bullish Candlestick Pattern बनवून पुढच्या दिवसाच्या कॅन्डलने "
            "त्या पॅटर्नच्या High वर क्लोजिंग दिलेले किंवा Pullback घेणारे स्टॉक्स."
        )

        col1, col2, col3, col4 = st.columns(4)
        with col1:
            max_open_gap_pct = st.slider("Intraday कमाल Open Gap (%)", 0.2, 2.5, 1.0, 0.1)
        with col2:
            max_already_moved_pct = st.slider("आधीच झालेली कमाल मूव्ह मर्यादा (%)", 0.8, 3.5, 2.0, 0.1)
        with col3:
            bias_filter = st.selectbox("दिशा निवडा (Direction)", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])
        with col4:
            min_vol_mult = st.slider("1D किमान व्हॉल्यूम (सरासरीच्या पट)", 0.8, 3.0, 1.15, 0.05)

        st.markdown("#### ⚡ Intraday Smart Money & Pre-Momentum पॅरामीटर्स (5m)")
        p1, p2, p3, p4 = st.columns(4)
        with p1:
            pre_vol_mult = st.slider("5m व्हॉल्यूम बिल्ड-अप (x)", 1.0, 3.5, 1.2, 0.05)
        with p2:
            pre_squeeze_pct = st.slider("रेंज संकोच मर्यादा (%)", 0.4, 3.0, 1.4, 0.05)
        with p3:
            pre_near_pct = st.slider("PDH/PDL किंवा ORB जवळील अंतर (%)", 0.1, 1.5, 0.6, 0.05)
        with p4:
            pre_min_rsi = st.slider("5m RSI थ्रेशोल्ड", 48.0, 65.0, 50.0, 1.0)

        with st.expander("📈 Swing Trade (1D Bullish Pattern + Pullback + 5-Rule) Parameters", expanded=False):
            c1, c2, c3 = st.columns(3)
            with c1:
                min_price = st.number_input("Min Price (₹)", min_value=1.0, value=50.0, step=10.0, key="comb_min_p")
                max_price = st.number_input("Max Price (₹)", min_value=10.0, value=50000.0, step=500.0, key="comb_max_p")
            with c2:
                min_vol_ratio = st.slider("Min Volume Multiplier (vs 20 SMA)", 0.5, 5.0, 0.8, 0.1, key="comb_vol")
                support_tol_pct = st.slider("EMA Pullback / Support Tolerance (%)", 0.5, 5.0, 2.5, 0.25, key="comb_ret")
            with c3:
                min_turnover_cr = st.number_input("Min Turnover (₹ Cr)", min_value=0.1, value=5.0, step=1.0, key="comb_turn")
                exclude_bearish = st.checkbox("Bearish News वगळा", value=True, key="comb_bear")

        opt_c1, opt_c2, opt_c3 = st.columns(3)
        with opt_c1:
            enable_smc_intraday = st.checkbox("🧠 Intraday Smart Money Pre-Move (<=1% Open)", value=True)
            enable_pre_momentum = st.checkbox("⚡ Intraday Pre-Momentum स्टॉक्स शोधा", value=True)
            require_vwap_ema = st.checkbox("📊 VWAP व 9/20 Intraday EMA अट लागू करा", value=True)
        with opt_c2:
            enable_swing_pattern_pullback = st.checkbox("📈 Swing Trade: 1D Bullish Pattern High Close + Pullback", value=True)
            enable_n500_5rule = st.checkbox("🎯 Swing Trade: 5-Rule Setup स्टॉक्स शोधा", value=False)
            require_orb_or_pdhl_vol = st.checkbox("🎯 फक्त PDH/PDL किंवा 9:15–9:20 ORB जवळच मर्यादित ठेवा", value=False)
        with opt_c3:
            enable_1d_5m_confirm = st.checkbox("🕯️ Intraday: 1D Candlestick + 5m कन्फर्मेशन दाखवा", value=True)
            notify_on_scan = st.checkbox("📲 स्टॉक्सचे Telegram + Mobile अलर्ट पाठवा", value=True)

        bg_col1, bg_col2 = st.columns([2, 1])
        with bg_col1:
            bg_auto_timed = st.checkbox(
                "🤖 ऑटो-शेड्यूल अलर्ट्स: Intraday सकाळी 9:15–9:45 व Swing Trade दुपारी 3:00–3:25 दरम्यान ऑटो-स्कॅन सुरू ठेवा",
                value=False
            )
        with bg_col2:
            run_bg_now = st.button("🔔 आताच बॅकग्राउंड अलर्ट चेक करा")

        if run_bg_now or bg_auto_timed:
            now_ist = datetime.now(IST)
            cur_t = now_ist.time()
            in_timed_window = (now_ist.weekday() < 5) and (
                (dt_time(9, 15) <= cur_t <= dt_time(9, 45)) or (dt_time(15, 0) <= cur_t <= dt_time(15, 25))
            )
            cur_st = load_store()
            if run_bg_now or in_timed_window:
                cnt, status_msg = run_background_alert_cycle(
                    stock_universe=merged_unique_list,
                    cid=cur_st.get("client_id", "").strip(),
                    token=cur_st.get("access_token", "").strip(),
                    tg_token=cur_st.get("telegram_bot_token", "").strip(),
                    tg_chat_id=cur_st.get("telegram_chat_id", "").strip(),
                    ntfy_topic=cur_st.get("ntfy_topic", "").strip(),
                    min_vol_mult=min_vol_mult,
                    enable_smc_intraday=enable_smc_intraday,
                    max_open_gap_pct=max_open_gap_pct,
                    max_already_moved_pct=max_already_moved_pct,
                    enable_1d_5m_confirm=enable_1d_5m_confirm,
                    enable_pre_momentum=enable_pre_momentum,
                    pre_vol_mult=pre_vol_mult,
                    pre_squeeze_pct=pre_squeeze_pct,
                    pre_near_pct=pre_near_pct,
                    pre_min_rsi=pre_min_rsi,
                    require_vwap_ema=require_vwap_ema,
                    require_orb_or_pdhl_vol=require_orb_or_pdhl_vol,
                    enable_swing_pattern_pullback=enable_swing_pattern_pullback,
                    enable_n500_5rule=enable_n500_5rule,
                    n500_min_price=min_price,
                    n500_max_price=max_price,
                    n500_min_vol_ratio=min_vol_ratio,
                    n500_min_turnover=min_turnover_cr * 1_00_00_000,
                    n500_support_tol=support_tol_pct / 100.0,
                    n500_exclude_bearish=exclude_bearish,
                    include_indices=True,
                    enforce_time_windows=(not run_bg_now),
                )
                if cnt > 0:
                    st.success(f"📲 {cnt} नवीन अलर्ट Telegram व मोबाईल नोटिफिकेशनवर पाठवले आहेत!")
                elif run_bg_now:
                    st.caption(f"बॅकग्राउंड अलर्ट तपासणी पूर्ण ({status_msg}). नवीन अलर्ट नाहीत.")

        st_data = load_alert_state()
        if st_data.get("alerts"):
            with st.expander("📋 आज पाठवलेले सर्व अलर्ट्स (Intraday / Swing Trade / Index)", expanded=False):
                st.dataframe(pd.DataFrame(st_data["alerts"]), use_container_width=True, hide_index=True)

        if st.button("🚀 एकत्रित स्कॅन सुरू करा (Intraday + Swing Trade)", type="primary", use_container_width=True):
            current_store = load_store()
            active_token = current_store.get("access_token", "").strip()
            active_cid = current_store.get("client_id", "").strip()
            tg_tok_val = current_store.get("telegram_bot_token", "").strip()
            tg_cid_val = current_store.get("telegram_chat_id", "").strip()
            ntfy_val = current_store.get("ntfy_topic", "").strip()

            if not active_token or not active_cid:
                st.warning("कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
            else:
                params = {
                    "cid": active_cid,
                    "token": active_token,
                    "bias_filter": bias_filter,
                    "enable_smc_intraday": enable_smc_intraday,
                    "max_open_gap_pct": max_open_gap_pct,
                    "max_already_moved_pct": max_already_moved_pct,
                    "pre_vol_mult": pre_vol_mult,
                    "pre_squeeze_pct": pre_squeeze_pct,
                    "pre_near_pct": pre_near_pct,
                    "pre_min_rsi": pre_min_rsi,
                    "require_vwap_ema": require_vwap_ema,
                    "require_orb_or_pdhl_vol": require_orb_or_pdhl_vol,
                    "enable_pre_momentum": enable_pre_momentum,
                    "enable_swing_pattern_pullback": enable_swing_pattern_pullback,
                    "enable_n500_5rule": enable_n500_5rule,
                    "min_price": min_price,
                    "max_price": max_price,
                    "min_vol_ratio": min_vol_ratio,
                    "min_turnover": min_turnover_cr * 1_00_00_000,
                    "support_tol": support_tol_pct / 100.0,
                    "exclude_bearish": exclude_bearish,
                    "enable_1d_5m_confirm": enable_1d_5m_confirm,
                    "min_vol_mult": min_vol_mult,
                }

                smc_intraday_list = []
                pre_mom_list = []
                swing_pattern_list = []
                five_rule_matches = []
                matches = []
                bullish_15_to_5 = []
                bearish_15_to_5 = []
                errors = []

                df_ok_count = 0
                within_gap_count = 0

                alert_state = load_alert_state()
                sent_keys_set = set(alert_state.get("sent_keys", []))
                sent_alerts_now = 0

                total = len(merged_unique_list)
                prog_bar = st.progress(0)
                status_line = st.empty()

                with ThreadPoolExecutor(max_workers=14) as executor:
                    future_to_item = {
                        executor.submit(_scan_single_stock_worker, item, params): item
                        for item in merged_unique_list
                    }
                    completed = 0
                    for fut in as_completed(future_to_item):
                        completed += 1
                        res_item = fut.result()
                        if completed % 15 == 0 or completed == total:
                            prog_bar.progress(completed / total)
                            status_line.caption(f"⚡ वेगवान स्कॅन सुरू आहे: {completed}/{total} स्टॉक्स तपासले...")

                        if res_item.get("df_ok"):
                            df_ok_count += 1
                        if res_item.get("within_open_gap"):
                            within_gap_count += 1
                        if res_item.get("error") and len(errors) < 5:
                            errors.append(res_item["error"])

                        short_name = res_item["short_name"]
                        src_tag = res_item["src_tag"]
                        tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"

                        if res_item.get("smc"):
                            smc_hit = res_item["smc"]
                            smc_intraday_list.append(smc_hit)
                            if notify_on_scan:
                                smc_is_bull = smc_hit["Signal"].startswith("🟢")
                                d_key = f"{short_name}|{'Bullish' if smc_is_bull else 'Bearish'}|SMC_Intraday"
                                t_html = (
                                    f"<b>⚡ [INTRADAY] {smc_hit['Signal']}: {short_name}</b> ({src_tag})\n"
                                    f"Type: <b>Intraday</b> | LTP: <b>₹{smc_hit['LTP']}</b> | Time: {smc_hit['Time']}\n"
                                    f"Setup: {smc_hit['Setup']}\n<a href='{tv_url}'>Open Chart</a>"
                                )
                                a_row = {
                                    "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                                    "trade_type": "⚡ Intraday",
                                    "stock": short_name,
                                    "bias": smc_hit["Signal"],
                                    "ltp": smc_hit["LTP"],
                                    "detail": smc_hit["Setup"],
                                }
                                if dispatch_unique_notification(d_key, tg_tok_val, tg_cid_val, ntfy_val, t_html, f"[INTRADAY] {smc_hit['Signal']}: {short_name}", smc_hit["Setup"], a_row, sent_keys_set, alert_state):
                                    sent_alerts_now += 1

                        if res_item.get("pre"):
                            p_hit = res_item["pre"]
                            pre_mom_list.append(p_hit)
                            if notify_on_scan:
                                p_is_bull = p_hit["Signal"].startswith("🟢")
                                d_key = f"{short_name}|{'Bullish' if p_is_bull else 'Bearish'}|PreMom|{p_hit['Time']}"
                                t_html = (
                                    f"<b>⚡ [INTRADAY] {p_hit['Signal']}: {short_name}</b> ({src_tag})\n"
                                    f"Type: <b>Intraday</b> | LTP: <b>₹{p_hit['LTP']}</b> | VWAP: ₹{p_hit['VWAP']} | Time: {p_hit['Time']}\n"
                                    f"Setup: {p_hit['Setup']}\n<a href='{tv_url}'>Open Chart</a>"
                                )
                                a_row = {
                                    "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                                    "trade_type": "⚡ Intraday",
                                    "stock": short_name,
                                    "bias": p_hit["Signal"],
                                    "ltp": p_hit["LTP"],
                                    "detail": p_hit["Setup"],
                                }
                                if dispatch_unique_notification(d_key, tg_tok_val, tg_cid_val, ntfy_val, t_html, f"[INTRADAY] {p_hit['Signal']}: {short_name} ₹{p_hit['LTP']}", p_hit["Setup"], a_row, sent_keys_set, alert_state):
                                    sent_alerts_now += 1

                        if res_item.get("swing"):
                            sw_row = res_item["swing"]
                            swing_pattern_list.append(sw_row)
                            if notify_on_scan:
                                d_key = f"{short_name}|Swing1DPatternPullback|{sw_row['1D_Pattern']}"
                                t_html = (
                                    f"<b>📈 [SWING TRADE] {short_name}</b> ({src_tag})\n"
                                    f"Type: <b>Swing Trade</b> | Close: <b>₹{sw_row['Close']}</b>\n"
                                    f"Setup: {sw_row['Setup']}\n<a href='{tv_url}'>Open Chart</a>"
                                )
                                a_row = {
                                    "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                                    "trade_type": "📈 Swing Trade",
                                    "stock": short_name,
                                    "bias": sw_row["Signal"],
                                    "ltp": sw_row["Close"],
                                    "detail": sw_row["Setup"],
                                }
                                if dispatch_unique_notification(d_key, tg_tok_val, tg_cid_val, ntfy_val, t_html, f"[SWING TRADE] {short_name} ₹{sw_row['Close']}", sw_row["Setup"], a_row, sent_keys_set, alert_state):
                                    sent_alerts_now += 1

                        if res_item.get("five_rule"):
                            n_row = res_item["five_rule"]
                            five_rule_matches.append(n_row)
                            if notify_on_scan:
                                d_key = f"{short_name}|5RuleSetup|{n_row['Support_EMA']}|{n_row['Yest_Pattern']}"
                                det_s = f"{n_row['Support_EMA']} | {n_row['Yest_Pattern']} | Vol {n_row['Vol_Spike_x']}x"
                                t_html = (
                                    f"<b>🎯 [SWING TRADE - 5-Rule] {short_name}</b> ({src_tag})\n"
                                    f"Type: <b>Swing Trade</b> | Close: <b>₹{n_row['Close']}</b> | {det_s}\nRSI: {n_row['RSI_Yest_to_Now']}\n<a href='{tv_url}'>Open Chart</a>"
                                )
                                a_row = {
                                    "time": datetime.now(IST).strftime("%I:%M:%S %p"),
                                    "trade_type": "📈 Swing Trade",
                                    "stock": short_name,
                                    "bias": "🎯 5-Rule Match",
                                    "ltp": n_row["Close"],
                                    "detail": det_s,
                                }
                                if dispatch_unique_notification(d_key, tg_tok_val, tg_cid_val, ntfy_val, t_html, f"[SWING TRADE] 5-Rule: {short_name} ₹{n_row['Close']}", det_s, a_row, sent_keys_set, alert_state):
                                    sent_alerts_now += 1

                        if res_item.get("confirm_5m"):
                            matches.append(res_item["confirm_5m"])
                        if res_item.get("bull_15_5"):
                            bullish_15_to_5.append(res_item["bull_15_5"])
                        if res_item.get("bear_15_5"):
                            bearish_15_to_5.append(res_item["bear_15_5"])

                prog_bar.empty()
                status_line.empty()
                alert_state["sent_keys"] = list(sent_keys_set)
                save_alert_state(alert_state)

                st.session_state["screener_results"] = {
                    "smc_intraday_list": smc_intraday_list,
                    "pre_mom_list": pre_mom_list,
                    "swing_pattern_list": swing_pattern_list,
                    "five_rule_matches": five_rule_matches,
                    "matches": matches,
                    "bullish_15_to_5": bullish_15_to_5,
                    "bearish_15_to_5": bearish_15_to_5,
                    "errors": errors,
                    "sent_alerts": sent_alerts_now,
                    "df_ok_count": df_ok_count,
                    "within_gap_count": within_gap_count,
                    "total": total,
                    "completed_at": datetime.now(IST).strftime("%d-%b %I:%M:%S %p IST"),
                }

        res_data = st.session_state.get("screener_results")
        if res_data:
            st.success(
                f"✅ स्कॅन पूर्ण ({res_data['completed_at']}) | डेटा मिळालेले स्टॉक्स: **{res_data['df_ok_count']}/{res_data['total']}** | "
                f"<= {max_open_gap_pct}% Open Gap असलेले: **{res_data['within_gap_count']}**"
            )
            if res_data.get("sent_alerts", 0) > 0:
                st.info(f"📲 {res_data['sent_alerts']} नवीन स्टॉक्सचे नोटिफिकेशन Telegram आणि मोबाईलवर पाठवले आहेत!")

            if res_data.get("errors"):
                with st.expander("⚠️ स्कॅन दरम्यान आलेले एरर्स", expanded=False):
                    for err in res_data["errors"]:
                        st.code(err)

            smc_intraday_list = res_data["smc_intraday_list"]
            pre_mom_list = res_data["pre_mom_list"]
            swing_pattern_list = res_data["swing_pattern_list"]
            five_rule_matches = res_data["five_rule_matches"]
            matches = res_data["matches"]
            bullish_15_to_5 = res_data["bullish_15_to_5"]
            bearish_15_to_5 = res_data["bearish_15_to_5"]

            if enable_smc_intraday:
                st.subheader("🧠 [INTRADAY — सकाळी 9:45 पर्यंत] Smart Money Pre-Move स्टॉक्स (<=1% Open, मोठी मूव्ह होण्याआधी)")
                if smc_intraday_list:
                    df_smc = pd.DataFrame(smc_intraday_list).drop_duplicates(subset=["Stock", "Signal"])
                    st.success(f"⚡ मोठी मूव्ह देण्याआधीचे {len(df_smc)} Intraday Smart Money स्टॉक्स सापडले!")
                    st.dataframe(
                        df_smc,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("सध्याच्या पॅरामीटर्समध्ये <=1% ओपन व Smart Money निकषानुसार कोणताही Intraday Pre-Move स्टॉक आढळला नाही.")
                st.divider()

            if enable_pre_momentum:
                st.subheader("⚡ [INTRADAY — सकाळी 9:45 पर्यंत] Pre-Momentum स्टॉक्स (<=1% Open + VWAP/EMA + Squeeze + Vol)")
                if pre_mom_list:
                    df_pre = pd.DataFrame(pre_mom_list).drop_duplicates(subset=["Stock", "Signal", "Time"])
                    st.success(f"🔥 पॅरामीटर्समध्ये बसणारे {len(df_pre)} Intraday Pre-Momentum स्टॉक्स सापडले!")
                    st.dataframe(
                        df_pre,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("सध्याच्या Intraday Pre-Momentum निकषांनुसार कोणताही स्टॉक आढळला नाही.")
                st.divider()

            if enable_swing_pattern_pullback:
                st.subheader("📈 [SWING TRADE — दुपारी 3:00 ते 3:25] 1D Bullish Candlestick Pattern High Close & Pullback स्टॉक्स")
                if swing_pattern_list:
                    df_sw = pd.DataFrame(swing_pattern_list).drop_duplicates(subset=["Stock"])
                    st.success(f"🎯 Swing Trade साठी योग्य {len(df_sw)} युनिक स्टॉक्स सापडले!")
                    st.dataframe(
                        df_sw,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("सध्या 1D Bullish Pattern High वर क्लोज किंवा Pullback देणारा स्टॉक आढळला नाही.")
                st.divider()

            if enable_n500_5rule:
                st.subheader("🎯 [SWING TRADE — दुपारी 3:00 ते 3:25] 5-Rule Technical Setup स्टॉक्स (युनिक यादी)")
                if five_rule_matches:
                    df_5r = pd.DataFrame(five_rule_matches).drop_duplicates(subset=["Stock"])
                    cols_5r = [
                        "Trade_Type", "Stock", "Group", "Close", "Prev_High", "Support_EMA", "Yest_Pattern",
                        "RSI_Yest_to_Now", "Vol_Spike_x", "Turnover_Cr", "News Sentiment", "Chart"
                    ]
                    df_5r = df_5r[[c for c in cols_5r if c in df_5r.columns]]
                    st.success(f"✅ पॅरामीटर्स पूर्ण करणारे {len(df_5r)} Swing Trade स्टॉक्स सापडले!")
                    st.dataframe(
                        df_5r,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("सध्याच्या 5-Rule पॅरामीटर्सनुसार कोणताही स्टॉक जुळला नाही.")
                st.divider()

            if enable_1d_5m_confirm:
                st.subheader("⏱️ [INTRADAY] पहिल्या 15m कॅन्डल क्लोज नंतर पुढच्या 5m कॅन्डल क्लोज झालेले स्टॉक्स")
                col_b, col_s = st.columns(2)

                with col_b:
                    st.markdown("### 🟢 Bullish Intraday स्टॉक्सची यादी")
                    if bullish_15_to_5:
                        df_b15 = pd.DataFrame(bullish_15_to_5).drop_duplicates(subset=["Stock"])
                        st.success(f"एकूण {len(df_b15)} Bullish Intraday स्टॉक्स")
                        st.dataframe(
                            df_b15,
                            column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                            use_container_width=True,
                            hide_index=True
                        )
                    else:
                        st.info("सध्या कोणताही Bullish स्टॉक आढळला नाही.")

                with col_s:
                    st.markdown("### 🔴 Bearish Intraday स्टॉक्सची यादी")
                    if bearish_15_to_5:
                        df_s15 = pd.DataFrame(bearish_15_to_5).drop_duplicates(subset=["Stock"])
                        st.error(f"एकूण {len(df_s15)} Bearish Intraday स्टॉक्स")
                        st.dataframe(
                            df_s15,
                            column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                            use_container_width=True,
                            hide_index=True
                        )
                    else:
                        st.info("सध्या कोणताही Bearish स्टॉक आढळला नाही.")

                st.divider()
                st.subheader("🕯️ [INTRADAY] 1D Candlestick + 5m फॉलो-अप कन्फर्मेशन स्टॉक्स")
                if matches:
                    df_m15 = pd.DataFrame(matches).drop_duplicates(subset=["Stock", "Signal"])
                    st.success(f"🎉 एकूण {len(df_m15)} Intraday स्टॉक्समध्ये पॅटर्न + 5m कन्फर्मेशन सापडले!")
                    st.dataframe(
                        df_m15,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("सध्या दिलेल्या निकषानुसार कोणताही स्टॉक सापडला नाही.")

    render_combined_screener_tab()

    st.divider()
    with st.expander("🧭 Multi-Timeframe (MTF) 20 SMA + Candlestick Scanner (API-Quota Safe)", expanded=True):
        st.caption(
            "सर्व स्टॉक्सवर एकाच वेळी 5m/15m कॉल्स न मारता प्रथम **1D वरून टॉप picks** निवडले जातात आणि नंतरच "
            "**F&O Intraday (1D + 15m + 5m)** किंवा **Nifty 500 Swing (1D + 15m)** स्कोअरिंग केले जाते."
        )
        mtf_c1, mtf_c2 = st.columns(2)
        with mtf_c1:
            fno_mtf_cap = st.slider("F&O pre-filter cap (API safe)", 4, 20, 8, key="mtf_fno_cap")
            run_fno_mtf = st.button("⚡ Scan F&O MTF (1D → 15m → 5m)", key="btn_fno_mtf", use_container_width=True)
        with mtf_c2:
            n500_mtf_cap = st.slider("Nifty 500 pre-filter cap (API safe)", 5, 30, 15, key="mtf_n500_cap")
            run_n500_mtf = st.button("📈 Scan Nifty 500 Swing MTF (1D → 15m)", key="btn_n500_mtf", use_container_width=True)

        if run_fno_mtf or run_n500_mtf:
            cur_st_mtf = load_store()
            tok_mtf = cur_st_mtf.get("access_token", "").strip()
            cid_mtf = cur_st_mtf.get("client_id", "").strip()
            if not tok_mtf or not cid_mtf:
                st.warning("कृपया आधी वर जाऊन Fyers Access Token जनरेट करा.")
            else:
                fyers_mtf = fyersModel.FyersModel(client_id=cid_mtf, is_async=False, token=tok_mtf, log_path="")
                fetcher_mtf = make_fyers_mtf_fetcher(fyers_mtf)
                if run_fno_mtf:
                    fno_syms = [it[0] for it in fno_list]
                    with st.spinner("Scanning F&O 1D → 15m → 5m..."):
                        df_mtf = run_tiered_mtf_scan(
                            symbols=fno_syms,
                            fetch_history_fn=fetcher_mtf,
                            mode="INTRADAY_FNO",
                            pre_filter_cap=fno_mtf_cap,
                        )
                    st.session_state["mtf_last_df"] = df_mtf
                    st.session_state["mtf_last_label"] = "F&O Intraday MTF (1D + 15m + 5m)"
                elif run_n500_mtf:
                    n500_syms = [it[0] for it in n500_list]
                    with st.spinner("Scanning Nifty 500 1D → 15m..."):
                        df_mtf = run_tiered_mtf_scan(
                            symbols=n500_syms,
                            fetch_history_fn=fetcher_mtf,
                            mode="SWING_N500",
                            pre_filter_cap=n500_mtf_cap,
                        )
                    st.session_state["mtf_last_df"] = df_mtf
                    st.session_state["mtf_last_label"] = "Nifty 500 Swing MTF (1D + 15m)"

        if "mtf_last_df" in st.session_state:
            df_show_mtf = st.session_state["mtf_last_df"]
            lbl_show_mtf = st.session_state.get("mtf_last_label", "MTF Scan")
            st.markdown(f"**{lbl_show_mtf}**")
            if df_show_mtf is None or df_show_mtf.empty:
                st.warning("कोणतेही MTF 20 SMA सेटअप्स सापडले नाहीत किंवा हिस्टरी डेटा रिकामा आला.")
            else:
                st.dataframe(
                    df_show_mtf,
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True,
                )


# ==============================================================================
# ==============================================================================
# TAB 4A (VIDEO LOGIC): SMART MONEY FLOW + MTF ORDER BLOCK & BR BREAKOUT
# ==============================================================================
if selected_tab == TAB_OPTIONS[3]:
    st.divider()
    with st.expander("🌊 Smart Money Flow (SMF) + MTF Order Block & BR Breakout Screener (व्हिडिओ लॉजिक)", expanded=True):
        st.caption(
            "व्हिडिओमधील लॉजिकवर आधारित अंदाजित (approximation) स्क्रीनर: "
            "**EMA Trend Ribbon (20/50)** + **1D Previous Low (Order Block / Demand Ref)** + "
            "**Breakout (`BR`)** + **Volume Spike**."
        )
        smf_c1, smf_c2, smf_c3, smf_c4, smf_c5 = st.columns(5)
        with smf_c1:
            smf_fast = st.number_input("Fast EMA", min_value=5, max_value=50, value=20, step=1, key="smf_fast")
        with smf_c2:
            smf_slow = st.number_input("Slow EMA", min_value=10, max_value=200, value=50, step=1, key="smf_slow")
        with smf_c3:
            smf_lookback = st.number_input("Breakout Lookback", min_value=5, max_value=60, value=20, step=1, key="smf_lb")
        with smf_c4:
            smf_vol_mult = st.slider("Volume Multiplier (x)", 1.0, 3.5, 1.5, 0.1, key="smf_vol")
        with smf_c5:
            smf_cap = st.slider("स्कॅन स्टॉक्स (API Safe)", 5, 60, 25, 5, key="smf_cap")

        if st.button("🌊 SMF + MTF Order Block (BR) स्टॉक्स शोधा", type="primary", use_container_width=True, key="btn_smf_scan"):
            cur_st_smf = load_store()
            tok_smf = cur_st_smf.get("access_token", "").strip()
            cid_smf = cur_st_smf.get("client_id", "").strip()
            if not tok_smf or not cid_smf:
                st.warning("कृपया आधी वर जाऊन Fyers Access Token जनरेट करा.")
            else:
                fyers_smf = fyersModel.FyersModel(client_id=cid_smf, is_async=False, token=tok_smf, log_path="")
                smf_hits = []
                smf_pool = fno_list[:smf_cap]
                p_smf = st.progress(0)
                st_smf = st.empty()
                for idx_s, (f_sym, s_name, sec) in enumerate(smf_pool):
                    p_smf.progress((idx_s + 1) / max(len(smf_pool), 1))
                    st_smf.caption(f"🌊 SMF स्कॅन: {idx_s + 1}/{len(smf_pool)} — {s_name}")
                    try:
                        df_d_s = get_candles(fyers_smf, f_sym, "D", 15)
                        df_5_s = get_closed_5m_df(get_candles(fyers_smf, f_sym, "5", 5))
                        if df_d_s.empty or df_5_s.empty:
                            continue
                        df_sig = compute_smf_mtf_signals(
                            df_5m=df_5_s,
                            df_1d=df_d_s,
                            ema_fast=int(smf_fast),
                            ema_slow=int(smf_slow),
                            lookback=int(smf_lookback),
                            vol_mult=float(smf_vol_mult),
                        )
                        if df_sig.empty:
                            continue
                        last = df_sig.iloc[-1]
                        if bool(last.get("screener_pass", False)):
                            sig_lbl = "🚀 BR Breakout" if bool(last.get("br_signal", False)) else "🟢 1D OB Bounce"
                            smf_hits.append({
                                "Signal": sig_lbl,
                                "Stock": s_name,
                                "Sector": sec,
                                "Time": last["datetime"].strftime("%d-%b %H:%M"),
                                "LTP": round(float(last["close"]), 2),
                                "Prev_1D_Low_OB": round(float(last["prev_d_low"]), 2) if pd.notna(last["prev_d_low"]) else None,
                                "EMA_Fast": round(float(last["ema_fast"]), 2),
                                "EMA_Slow": round(float(last["ema_slow"]), 2),
                                "Vol_x": round(float(last["vol_ratio"]), 2),
                                "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}",
                            })
                    except Exception:
                        pass
                p_smf.empty()
                st_smf.empty()
                st.session_state["smf_mtf_hits"] = smf_hits

        if "smf_mtf_hits" in st.session_state:
            smf_list = st.session_state["smf_mtf_hits"]
            if smf_list:
                st.success(f"🎯 {len(smf_list)} स्टॉक्समध्ये SMF Ribbon + MTF Order Block / BR Breakout सिग्नल सापडला!")
                st.dataframe(
                    pd.DataFrame(smf_list),
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("सध्याच्या पॅरामीटर्सनुसार कोणताही SMF + MTF Order Block / BR Breakout स्टॉक आढळला नाही.")

# ==============================================================================
# TAB 4B (STRICTLY INTRADAY): STRONG BOTTOM-ENTRY PRE-BULLISH + ENTRY/EXIT
# ==============================================================================
if selected_tab == TAB_OPTIONS[3]:
    st.divider()
    with st.expander("🎯 Strict Bottom-Entry Pre-Bullish Scanner (Entry Zone / Stop Loss / Exact Exit)", expanded=True):
        st.caption(
            "हा स्क्रीनर **फक्त Intraday** साठी आहे. खोटे सिग्नल्स (False Signals) टाळण्यासाठी: "
            "Open Gap <= 1%, Tight Base, RVOL >= 1.4x, Above VWAP & 9/20 EMA आणि Healthy RSI (52–68) "
            "असलेलेच स्टॉक्स **अचूक Bottom Entry Zone, Stop Loss आणि Exit Targets (T1/T2/T3)** सह दाखवतो."
        )
        be_c1, be_c2, be_c3, be_c4 = st.columns(4)
        with be_c1:
            be_max_gap = st.slider("कमाल Open Gap (%)", 0.3, 1.5, 1.0, 0.1, key="be_gap")
        with be_c2:
            be_min_rvol = st.slider("किमान Volume (RVOL x)", 1.0, 3.0, 1.4, 0.1, key="be_rvol")
        with be_c3:
            be_max_range = st.slider("Tight Base कमाल रेंज (%)", 0.4, 1.5, 0.9, 0.1, key="be_rng")
        with be_c4:
            be_max_scan = st.slider("स्कॅन स्टॉक्स मर्यादा (API Safe)", 10, 80, 30, 5, key="be_cap")

        if st.button("🚀 Strong Bottom-Entry Intraday स्टॉक्स शोधा (Entry/Exit सह)", type="primary", use_container_width=True, key="btn_be_scan"):
            cur_st_be = load_store()
            tok_be = cur_st_be.get("access_token", "").strip()
            cid_be = cur_st_be.get("client_id", "").strip()
            if not tok_be or not cid_be:
                st.warning("कृपया आधी वर जाऊन Fyers Access Token जनरेट करा.")
            else:
                fyers_be = fyersModel.FyersModel(client_id=cid_be, is_async=False, token=tok_be, log_path="")
                be_hits = []
                be_pool = fno_list[:be_max_scan]
                p_be = st.progress(0)
                st_be = st.empty()
                for idx_b, (f_sym, s_name, sec) in enumerate(be_pool):
                    p_be.progress((idx_b + 1) / max(len(be_pool), 1))
                    st_be.caption(f"⚡ तपासत आहे: {idx_b + 1}/{len(be_pool)} — {s_name}")
                    try:
                        df_d_b = get_candles(fyers_be, f_sym, "D", 15)
                        df_5_b = get_closed_5m_df(get_candles(fyers_be, f_sym, "5", 5))
                        hit = detect_intraday_bottom_entry_strict(
                            df_daily=df_d_b,
                            df_5m=df_5_b,
                            max_open_gap_pct=be_max_gap,
                            min_rvol=be_min_rvol,
                            max_range_pct=be_max_range,
                        )
                        if hit:
                            hit["Stock"] = s_name
                            hit["Sector"] = sec
                            hit["Chart"] = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}"
                            be_hits.append(hit)
                    except Exception:
                        pass
                p_be.empty()
                st_be.empty()
                be_hits.sort(key=lambda x: x["Confidence_%"], reverse=True)
                st.session_state["be_intraday_hits"] = be_hits

        if "be_intraday_hits" in st.session_state:
            be_list = st.session_state["be_intraday_hits"]
            if be_list:
                st.success(f"🎯 {len(be_list)} Strong Bottom-Entry Intraday स्टॉक्स सापडले (False Signals वगळून):")
                df_be = pd.DataFrame(be_list)[[
                    "Signal", "Confidence_%", "Stock", "Sector", "Time", "LTP",
                    "Bottom_Entry_Zone", "Stop_Loss", "Exit_T1", "Exit_T2", "Exit_T3",
                    "RR_Ratio", "RVOL", "Range_%", "RSI_5m", "Setup", "Chart"
                ]]
                st.dataframe(
                    df_be,
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("सध्याच्या कडक फिल्टर्समध्ये (Tight Base + RVOL + Above VWAP/EMA) कोणताही Intraday Bottom-Entry स्टॉक आढळला नाही.")

# ==============================================================================
# TAB 5: DEDICATED INVESTMENT & SWING STOCKS (ZERO INTRADAY MIX)
# ==============================================================================
elif selected_tab == TAB_OPTIONS[4]:
    st.subheader("💎 टॅब ५: Investment & Multi-Day Bullish Stocks (Intraday पासून पूर्ण वेगळे)")
    st.caption(
        "हा टॅब **फक्त Multi-Day Investment / Swing** स्टॉक्ससाठी आहे (Daily टाइमफ्रेम). "
        "यात **Tight Base Accumulation, 20/50 EMA Bounce, Above 200 EMA, Volume Confirmation** आणि **Zero False Signal** फिल्टर वापरला आहे."
    )
    inv_c1, inv_c2, inv_c3 = st.columns(3)
    with inv_c1:
        inv_min_vol = st.slider("किमान Daily Volume (x of 20D Avg)", 0.8, 3.0, 1.1, 0.1, key="inv_vol")
    with inv_c2:
        inv_max_rsi = st.slider("कमाल Daily RSI (Overbought टाळण्यासाठी)", 55.0, 75.0, 68.0, 1.0, key="inv_rsi")
    with inv_c3:
        inv_scan_cap = st.slider("किती Nifty 500 स्टॉक्स तपासायचे? (API Safe)", 20, 150, 50, 10, key="inv_cap")

    if st.button("💎 Strong Investment स्टॉक्स शोधा (Multi-Day Bullish)", type="primary", use_container_width=True, key="btn_inv_scan"):
        cur_st_inv = load_store()
        tok_inv = cur_st_inv.get("access_token", "").strip()
        cid_inv = cur_st_inv.get("client_id", "").strip()
        if not tok_inv or not cid_inv:
            st.warning("कृपया आधी वर जाऊन Fyers Access Token जनरेट करा.")
        else:
            fyers_inv = fyersModel.FyersModel(client_id=cid_inv, is_async=False, token=tok_inv, log_path="")
            inv_hits = []
            inv_pool = n500_list[:inv_scan_cap]
            p_inv = st.progress(0)
            st_inv = st.empty()
            for idx_i, (f_sym, s_name, sec) in enumerate(inv_pool):
                p_inv.progress((idx_i + 1) / max(len(inv_pool), 1))
                st_inv.caption(f"💎 तपासत आहे: {idx_i + 1}/{len(inv_pool)} — {s_name}")
                try:
                    df_d_i = get_candles(fyers_inv, f_sym, "D", 260)
                    if df_d_i.empty:
                        df_d_i = _fetch_nse_daily_candles_fallback(s_name, days_back=260)
                    hit_i = detect_investment_bullish_setup(
                        df_daily=df_d_i,
                        min_vol_ratio=inv_min_vol,
                        max_rsi=inv_max_rsi,
                    )
                    if hit_i:
                        hit_i["Stock"] = s_name
                        hit_i["Sector"] = sec
                        hit_i["Chart"] = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(s_name)}"
                        inv_hits.append(hit_i)
                except Exception:
                    pass
            p_inv.empty()
            st_inv.empty()
            inv_hits.sort(key=lambda x: x["Score_%"], reverse=True)
            st.session_state["investment_hits"] = inv_hits

    if "investment_hits" in st.session_state:
        inv_list = st.session_state["investment_hits"]
        if inv_list:
            st.success(f"💎 पुढील काही दिवसांत चांगली Bullish मूव्ह देऊ शकणारे {len(inv_list)} Investment स्टॉक्स सापडले!")
            df_inv = pd.DataFrame(inv_list)[[
                "Signal", "Score_%", "Stock", "Sector", "Close", "Day_Chg_%",
                "Entry_Zone", "Stop_Loss", "Target_1", "Target_2", "Target_3",
                "Vol_x", "RSI_1D", "Setup", "Chart"
            ]]
            st.dataframe(
                df_inv,
                column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("सध्याच्या कडक Investment निकषांनुसार (EMA Bounce / Tight Base + Volume) कोणताही स्टॉक आढळला नाही.")


# TAB 4: NEXT-DAY HIGH-IMPACT STOCK NEWS (MON–SUN)
# ==============================================================================
elif selected_tab == TAB_OPTIONS[5]:
    @st.fragment
    def render_news_tab_fragment():
        st.subheader("📰 टॅब ५: Next-Day High-Impact Stock News (पुढच्या दिवसावर सर्वाधिक परिणाम करणारे स्टॉक्स)")
        st.markdown(
            "प्रत्येक दिवशी आलेल्या ताज्या बातम्यांचे (Order Win, Quarterly Results, USFDA/SEBI, Dividend/Buyback, Brokerage Upgrade/Downgrade) "
            "विश्लेषण करून **पुढच्या ट्रेडिंग दिवशी ज्या स्टॉक्सवर सर्वात जास्त परिणाम (Gap-Up / Gap-Down / High Volatility)** दिसू शकतो ते स्टॉक्स Impact Score नुसार रँक करून दाखवते."
        )

        col_n1, col_n2, col_n3 = st.columns([2, 1, 1])
        with col_n1:
            news_limit = st.slider("किती स्टॉक्सच्या बातम्या तपासायच्या?", 20, len(merged_unique_list), min(80, len(merged_unique_list)), 10)
        with col_n2:
            sentiment_choice = st.selectbox("Next-Day Move Filter", ["All (Gap-Up, Gap-Down & Volatile)", "🟢 Gap-Up / Bullish Only", "🔴 Gap-Down / Bearish Only"])
        with col_n3:
            min_impact_choice = st.selectbox("किमान Impact पातळी", ["सर्व (All)", "⚡ High & Very High Only", "🔥 Very High Only"])

        if st.button("📰 पुढच्या दिवसाचे High-Impact News स्टॉक्स स्कॅन करा", type="primary"):
            all_news_hits = []
            progress_n = st.progress(0)
            status_n = st.empty()

            market_news = fetch_stock_news("Indian Stock Market Nifty Sensex", days_window=7)
            target_stocks = merged_unique_list[:news_limit]

            def _fetch_single_news(item):
                _, short_name, sector, src_tag = item
                news_items = fetch_stock_news(short_name, days_window=7)
                if not news_items:
                    return None
                impact_score, expected_move, catalyst_str, impact_level = evaluate_next_day_news_impact(news_items)
                if sentiment_choice.startswith("🟢") and not expected_move.startswith("🟢"):
                    return None
                if sentiment_choice.startswith("🔴") and not expected_move.startswith("🔴"):
                    return None
                if min_impact_choice == "⚡ High & Very High Only" and impact_score < 7.0:
                    return None
                if min_impact_choice == "🔥 Very High Only" and impact_score < 12.0:
                    return None
                tv_url = f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}"
                return {
                    "Impact_Level": impact_level,
                    "Impact_Score": impact_score,
                    "Next_Day_Outlook": expected_move,
                    "Stock": short_name,
                    "Group": src_tag,
                    "Sector": sector,
                    "Key_Catalyst": catalyst_str,
                    "Published_IST": news_items[0]["published"],
                    "Source": news_items[0]["source"],
                    "Top_Headline": news_items[0]["title"],
                    "Read_Article": news_items[0]["eng_link"],
                    "Chart": tv_url,
                    "All_News": news_items,
                }

            with ThreadPoolExecutor(max_workers=12) as ex_news:
                futs = [ex_news.submit(_fetch_single_news, it) for it in target_stocks]
                done_n = 0
                for f in as_completed(futs):
                    done_n += 1
                    if done_n % 10 == 0 or done_n == len(target_stocks):
                        progress_n.progress(done_n / len(target_stocks))
                        status_n.caption(f"Analyzing News: {done_n}/{len(target_stocks)}")
                    res_n = f.result()
                    if res_n:
                        all_news_hits.append(res_n)

            progress_n.empty()
            status_n.empty()
            all_news_hits.sort(key=lambda x: x["Impact_Score"], reverse=True)
            st.session_state["news_results"] = {
                "market_news": market_news or [],
                "hits": all_news_hits,
            }

        n_res = st.session_state.get("news_results")
        if n_res:
            market_news = n_res.get("market_news", [])
            if market_news:
                st.markdown("### 🌐 Broad Market & Global Cues (Next-Day Impact)")
                for mn in market_news[:6]:
                    st.markdown(
                        f"- **{mn['sentiment']}** ({mn['published']} | *{mn['source']}*): **{mn['title']}** — [Read Full Article]({mn['eng_link']})"
                    )
                st.divider()

            all_news_hits = n_res.get("hits", [])
            if all_news_hits:
                st.success(f"🎯 पुढच्या ट्रेडिंग दिवशी बातमीचा जास्त परिणाम होऊ शकणारे {len(all_news_hits)} स्टॉक्स सापडले!")

                top_watchlist = all_news_hits[:4]
                w_cols = st.columns(len(top_watchlist))
                for idx_w, w_item in enumerate(top_watchlist):
                    with w_cols[idx_w]:
                        st.metric(
                            label=f"#{idx_w + 1} {w_item['Stock']} ({w_item['Group']})",
                            value=f"Score: {w_item['Impact_Score']}",
                            delta=w_item["Next_Day_Outlook"]
                        )
                        st.caption(f"**{w_item['Impact_Level']}** | {w_item['Key_Catalyst']}")

                summary_df = pd.DataFrame(all_news_hits)[[
                    "Impact_Level", "Impact_Score", "Next_Day_Outlook", "Stock", "Group",
                    "Key_Catalyst", "Published_IST", "Source", "Top_Headline", "Read_Article", "Chart"
                ]]
                st.dataframe(
                    summary_df,
                    column_config={
                        "Read_Article": st.column_config.LinkColumn("Article Link", display_text="Read Full (EN)"),
                        "Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart"),
                    },
                    use_container_width=True,
                    hide_index=True
                )

                st.subheader("सविस्तर बातम्या (English) — Impact Score क्रमाने")
                for item in all_news_hits:
                    with st.expander(f"{item['Impact_Level']} ({item['Impact_Score']}) | {item['Next_Day_Outlook']} | {item['Stock']} ({item['Sector']})", expanded=False):
                        for n in item["All_News"]:
                            line_md = (
                                f"- **{n['sentiment']}** ({n['published']} | *{n['source']}*): **{n['title']}**  \n"
                                f"  👉 [Read Full Article (English)]({n['eng_link']})"
                            )
                            st.markdown(line_md)
            else:
                st.info("निवडलेल्या निकषांनुसार पुढच्या दिवसावर जास्त परिणाम करणारी बातमी आढळली नाही.")

    render_news_tab_fragment()


# ==============================================================================
# TAB 5: INTRADAY BACKTESTING (5D / 14D ROOT CAUSE) & NEXT-DAY WATCHLIST
# ==============================================================================
elif selected_tab == TAB_OPTIONS[1]:
    @st.fragment
    def render_backtesting_tab():
        st.subheader("🔬 टॅब २: Top Gainers & Top Losers (2% ते 10%) बॅकटेस्टिंग व Parameter-wise Fit (%)")
        st.markdown(
            "संपूर्ण ७२३ स्टॉक्सचा जड डेटा न मागवता प्रथम **Fyers Live Quotes** मधून फक्त **2% ते 10% मोमेंट केलेले Top Gainers व Top Losers (कमाल ६ स्टॉक्स)** "
            "निवडले जातात (जेणेकरून API Limit येत नाही) — आणि प्रत्येक स्टॉक कोणत्या पॅरामीटरवर (Momentum, Smart Money, Candlestick, Chart Pattern, Volume) "
            "**किती टक्के (%)** बसतो हे सविस्तर टेबलमध्ये दाखवले जाते."
        )

        bt_c1, bt_c2, bt_c3, bt_c4 = st.columns(4)
        with bt_c1:
            bt_lookback_label = st.selectbox(
                "मागील कालावधी (Lookback Window)",
                ["गेले २ आठवडे (14 दिवस)", "गेले ५ दिवस (5 Trading Days)"],
                index=0,
                key="bt_lb_sel",
            )
            bt_lookback_days = 14 if "14" in bt_lookback_label else 5
        with bt_c2:
            bt_move_range = st.slider(
                "मोमेंट मर्यादा (% Min ते Max)",
                min_value=1.0,
                max_value=15.0,
                value=(2.0, 10.0),
                step=0.5,
                key="bt_mv_rng",
            )
            bt_min_move, bt_max_move = float(bt_move_range[0]), float(bt_move_range[1])
        with bt_c3:
            bt_top_n = st.selectbox(
                "कमाल किती टॉप स्टॉक्स तपासायचे? (API Limit Safe <= 6)",
                [2, 4, 6],
                index=2,
                key="bt_topn",
            )
        with bt_c4:
            bt_focus_stock = st.text_input("विशिष्ट स्टॉक तपासा (ऐच्छिक, उदा. MPHASIS)", value="", key="bt_focus_sym").strip().upper()

        bt_d1, bt_d2 = st.columns([1, 2])
        with bt_d1:
            bt_date_in = st.date_input("तपासणीची तारीख (Date)", value=datetime.now(IST).date(), key="bt_dt_in")
        with bt_d2:
            bt_bias_choice = st.selectbox(
                "बॅकटेस्टिंग दिशा (Direction)",
                ["दोन्ही (Top Gainers & Top Losers)", "फक्त Bullish मोमेंट स्टॉक्स (Top Gainers)", "फक्त Bearish मोमेंट स्टॉक्स (Top Losers)"],
                index=0,
                key="bt_dir_sel",
            )

        st.info("💡 **API Quota बचत टिप:** दुपारी ३:३० PM नंतर अ‍ॅप आपोआप NSE डेटाचा वापर करून तुमचा Fyers ५,०००/दिवस कोटा सुरक्षित ठेवते, आणि Fyers कोटा संपल्यास (`-360`) आपोआप NSE Historical डेटावरून निकाल दाखवते.")
        if st.button("🔬 Top Gainers & Losers (2%–10%, Max 6) बॅकटेस्टिंग व Parameter % काढा", type="primary", use_container_width=True):
            current_store = load_store()
            active_token = current_store.get("access_token", "").strip()
            active_cid = current_store.get("client_id", "").strip()

            if not active_token or not active_cid:
                st.warning("⚠️ बॅकटेस्टिंग डेटा मिळवण्यासाठी कृपया वर जाऊन Fyers Access Token जनरेट करा.")
            else:
                fyers_bt = fyersModel.FyersModel(client_id=active_cid, is_async=False, token=active_token, log_path="")
                stat_bt = st.empty()
                stat_bt.caption(f"⚡ पायरी १: ७२३ स्टॉक्समधून {bt_min_move}% ते {bt_max_move}% मोमेंट करणारे Top Gainers & Losers शोधत आहे...")

                # Step 1: Fast bulk quotes pre-filter (with NSE fallback) -> picks at most `bt_top_n` (<= 6) stocks
                shortlisted_items, total_gainers_band, total_losers_band, quote_api_err = _fetch_bulk_quotes_movers(
                    fyers=fyers_bt,
                    stock_universe=merged_unique_list,
                    min_pct=bt_min_move,
                    max_pct=bt_max_move,
                    bias_choice=bt_bias_choice,
                    max_stocks=min(int(bt_top_n), 6),
                )
                if quote_api_err:
                    sample_errors = [quote_api_err]
                else:
                    sample_errors = []

                # Fallback if quotes API returned empty (e.g., after market hours/holiday or historical date)
                if not shortlisted_items:
                    stat_bt.caption("⚠️ Live Quotes मधून रेंज न मिळाल्याने F&O प्रमुख स्टॉक्समधून कमाल ६ स्टॉक्स तपासत आहे...")
                    shortlisted_items = list(merged_unique_list)[:min(int(bt_top_n), 6)]

                # Add optional focus stock if entered (kept within safe limit)
                if bt_focus_stock:
                    clean_focus = bt_focus_stock.replace("NSE:", "").replace("-EQ", "")
                    if not any(it[1] == clean_focus for it in shortlisted_items):
                        matched_u = [it for it in merged_unique_list if it[1] == clean_focus]
                        focus_tuple = matched_u[0] if matched_u else (f"NSE:{clean_focus}-EQ", clean_focus, "Selected Stock", "Custom")
                        shortlisted_items = [focus_tuple] + shortlisted_items[:5]

                bt_params = {
                    "cid": active_cid,
                    "token": active_token,
                    "lookback_days": bt_lookback_days,
                    "min_move_pct": bt_min_move,
                    "max_move_pct": bt_max_move,
                    "target_date_str": bt_date_in.strftime("%Y-%m-%d"),
                }

                movers_all = []
                tomorrow_all = []
                focus_result = None
                fetched_cnt = 0
                date_matched_cnt = 0

                total_bt = len(shortlisted_items)
                prog_bt = st.progress(0)

                # Only analyze <= 6 shortlisted stocks sequentially/low-concurrency -> Zero API rate limit issues
                with ThreadPoolExecutor(max_workers=3) as ex_bt:
                    futs = {ex_bt.submit(_backtest_single_stock_worker, it, bt_params): it for it in shortlisted_items}
                    done_bt = 0
                    for fut in as_completed(futs):
                        done_bt += 1
                        prog_bt.progress(done_bt / max(total_bt, 1))
                        stat_bt.caption(f"🔬 पायरी २: निवडलेल्या {total_bt} टॉप स्टॉक्सचे सविस्तर ॲनालिसिस सुरू आहे ({done_bt}/{total_bt})...")

                        res_b = fut.result()
                        if res_b.get("fetched"):
                            fetched_cnt += 1
                        if res_b.get("date_matched"):
                            date_matched_cnt += 1
                        if res_b.get("error") and len(sample_errors) < 5:
                            sample_errors.append(res_b["error"])

                        if bt_focus_stock and res_b["short_name"] == bt_focus_stock.replace("NSE:", "").replace("-EQ", ""):
                            focus_result = res_b

                        if res_b.get("intraday_mover"):
                            mv = res_b["intraday_mover"]
                            if bt_bias_choice.startswith("फक्त Bullish") and mv["Bias"] != "Bullish":
                                pass
                            elif bt_bias_choice.startswith("फक्त Bearish") and mv["Bias"] != "Bearish":
                                pass
                            else:
                                movers_all.append(mv)

                        if res_b.get("tomorrow_candidate"):
                            tomorrow_all.append(res_b["tomorrow_candidate"])

                prog_bt.empty()
                stat_bt.empty()

                movers_all.sort(key=lambda x: x["Mover_Score"], reverse=True)
                tomorrow_all.sort(key=lambda x: x["Setup_Score"], reverse=True)

                st.session_state["backtest_results"] = {
                    "date_str": bt_date_in.strftime("%d-%b-%Y"),
                    "lookback_days": bt_lookback_days,
                    "top_n": min(int(bt_top_n), 6),
                    "min_mv": bt_min_move,
                    "max_mv": bt_max_move,
                    "total_gainers_band": total_gainers_band,
                    "total_losers_band": total_losers_band,
                    "focus_stock": bt_focus_stock.replace("NSE:", "").replace("-EQ", ""),
                    "focus_result": focus_result,
                    "movers": movers_all[:6],
                    "tomorrow": tomorrow_all[:6],
                    "fetched_cnt": fetched_cnt,
                    "date_matched_cnt": date_matched_cnt,
                    "total_bt": total_bt,
                    "sample_errors": sample_errors,
                }

        bt_res = st.session_state.get("backtest_results")
        if bt_res:
            sel_dt = bt_res["date_str"]
            lb_d = bt_res["lookback_days"]
            top_n_show = bt_res["top_n"]
            movers = bt_res.get("movers", [])
            tomorrow_list = bt_res.get("tomorrow", [])

            st.caption(
                f"📊 API-Safe स्कॅन स्थिती: ७२३ मधून **{bt_res.get('min_mv', 2.0)}%–{bt_res.get('max_mv', 10.0)}%** रेंजमधील एकूण Gainers: **{bt_res.get('total_gainers_band', 0)}**, "
                f"Losers: **{bt_res.get('total_losers_band', 0)}** | "
                f"तपासलेले टॉप स्टॉक्स (Max 6): **{bt_res.get('total_bt', 0)}** | "
                f"डेटा मिळालेले: **{bt_res.get('fetched_cnt', 0)}**"
            )
            if bt_res.get("fetched_cnt", 0) == 0:
                st.error("⚠️ Fyers API मधून निवडलेल्या स्टॉक्सचा डेटा मिळालेला नाही. खालील Fyers API प्रतिसाद तपासा (Token Expired किंवा App ID फॉरमॅट तपासा):")
                if bt_res.get("sample_errors"):
                    for e_msg in bt_res["sample_errors"][:3]:
                        st.code(e_msg)

            # --- Focus Stock Deep Dive (if entered) ---
            f_stock = bt_res.get("focus_stock")
            f_data = bt_res.get("focus_result")
            if f_stock and f_data:
                st.markdown(f"### 🔍 निवडलेला स्टॉक विश्लेषण: **{f_stock}** ({sel_dt})")
                if f_data.get("intraday_mover"):
                    fm = f_data["intraday_mover"]
                    st.success(
                        f"**{fm['Direction']}** | Open: ₹{fm['Open']} → Close/LTP: **₹{fm['Close_LTP']}** "
                        f"(Day Chg: **{fm['Day_Chg_%']:+}%**, Overall Parameter Fit: **{fm['Overall_Fit_%']}**)"
                    )
                    st.caption(
                        f"Parameter Fit Breakdown → Momentum(2-10%): **{fm['Momentum(2-10%)_%']}** | "
                        f"Smart Money: **{fm['Smart_Money_%']}** | Candlestick: **{fm['Candlestick_%']}** | "
                        f"Chart Pattern: **{fm['Chart_Pattern_%']}** | Volume Surge: **{fm['Volume_Surge_%']}**"
                    )
                else:
                    st.caption(f"{sel_dt} रोजी {f_stock} हा {bt_res.get('min_mv', 2.0)}%–{bt_res.get('max_mv', 10.0)}% मोमेंट रेंजमध्ये नाही.")
                st.divider()

            # --- Parameter-Wise Fit (%) Table for Top Gainers & Losers (Max 6) ---
            st.markdown(f"### 🏆 {sel_dt} रोजी {bt_res.get('min_mv', 2.0)}% ते {bt_res.get('max_mv', 10.0)}% मोमेंट केलेल्या टॉप {len(movers)} स्टॉक्सचे Parameter Fit (%) विश्लेषण")
            if movers:
                df_param_fit = pd.DataFrame(movers)[[
                    "Direction", "Stock", "Group", "Close_LTP", "Day_Chg_%", "Intraday_Body_%", "Vol_x",
                    "Overall_Fit_%", "Momentum(2-10%)_%", "Smart_Money_%", "Candlestick_%",
                    "Chart_Pattern_%", "Volume_Surge_%", "Primary_Reasons", "Chart"
                ]]
                st.dataframe(
                    df_param_fit,
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True,
                )

                for idx_m, mv in enumerate(movers[:top_n_show]):
                    with st.expander(
                        f"#{idx_m + 1} {mv['Direction']} | {mv['Stock']} ({mv['Day_Chg_%']:+}%) — Overall Fit: {mv['Overall_Fit_%']} | "
                        f"SMC: {mv['Smart_Money_%']}, Candle: {mv['Candlestick_%']}, Chart: {mv['Chart_Pattern_%']}, Vol: {mv['Volume_Surge_%']}",
                        expanded=(idx_m < 2),
                    ):
                        st.markdown(f"**📅 गेल्या ५ दिवसांत काय घडले:** {mv['5D_Triggers']}")
                        st.markdown(f"**🗓️ गेल्या २ आठवड्यांत (14 दिवस) काय घडले:** {mv['14D_Triggers']}")
                        st.markdown(f"👉 [TradingView Chart उघडा ({mv['Stock']})]({mv['Chart']})")
            else:
                st.info(f"{sel_dt} रोजी {bt_res.get('min_mv', 2.0)}% ते {bt_res.get('max_mv', 10.0)}% मोमेंट रेंजमध्ये कोणताही स्टॉक आढळला नाही.")

            st.divider()

            # --- Tomorrow Watchlist: Parameter-wise Fit (%) ---
            st.markdown("### 🔮 निवडलेल्या टॉप स्टॉक्समधील उद्यासाठी (Next-Day Watchlist) Parameter Fit (%)")
            winning_codes_bull = set()
            winning_codes_bear = set()
            for mv in movers:
                if mv.get("Bias") == "Bullish":
                    winning_codes_bull.update(mv.get("Signature_Codes", []))
                else:
                    winning_codes_bear.update(mv.get("Signature_Codes", []))

            for tc in tomorrow_list:
                tc_codes = set(tc.get("Signature_Codes", []))
                is_bull_tc = tc["Expected_Move"].startswith("🟢")
                ref_codes = winning_codes_bull if is_bull_tc else winning_codes_bear
                if not ref_codes:
                    ref_codes = winning_codes_bull | winning_codes_bear

                overlap = len(tc_codes & ref_codes)
                if ref_codes:
                    code_match_ratio = overlap / max(len(ref_codes), 1)
                    score_strength_pct = min(tc["Setup_Score"] / 100.0, 1.0)
                    match_pct = round(min(99.0, max(25.0, (code_match_ratio * 60.0) + (score_strength_pct * 40.0))), 1)
                else:
                    match_pct = round(min(95.0, max(30.0, tc["Setup_Score"])), 1)

                tc["Overall_Match_%"] = f"{match_pct}%"
                tc["_sort_key"] = (match_pct * 10.0) + tc["Setup_Score"]

            tomorrow_list.sort(key=lambda x: x["_sort_key"], reverse=True)

            if tomorrow_list:
                df_tmrw = pd.DataFrame(tomorrow_list)[[
                    "Expected_Move", "Stock", "Group", "LTP", "Today_Chg_%", "Vol_x",
                    "Overall_Match_%", "Smart_Money_%", "Candlestick_%", "Chart_Pattern_%",
                    "Volume_Surge_%", "Active_Patterns_&_SMC", "Chart"
                ]]
                st.dataframe(
                    df_tmrw,
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("निवडलेल्या टॉप स्टॉक्समध्ये उद्यासाठी नवीन पॅटर्न सेटअप तयार झालेला नाही.")

    render_backtesting_tab()
