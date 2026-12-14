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

st.set_page_config(page_title="Bharat Market", page_icon="📊", layout="wide")
st.subheader("📊 Bharat Market")

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
OI_HISTORY_FILE = "oi_15m_history.json"
EOD_TECH_HISTORY_FILE = "eod_strong_movers_history.json"
DEFAULT_REDIRECT_URI = "https://trade.fyers.in/api-login/redirect-uri/index.html"

BULLISH_WORDS = [
    "order", "wins", "won", "bagged", "profit", "surge", "jump", "approval", "approved",
    "usfda", "dividend", "bonus", "buyback", "upgrade", "target raised", "outperform",
    "buy rating", "partnership", "contract", "acquisition", "acquire", "expansion", "strong",
    "record", "growth", "rises", "gains", "stake buy", "relief", "clearance", "rally", "boom"
]

BEARISH_WORDS = [
    "loss", "fall", "falls", "drop", "plunge", "penalty", "fine", "raid", "sebi", "notice",
    "downgrade", "cut", "sell rating", "fraud", "default", "resign", "resignation",
    "probe", "investigation", "recall", "warning", "weak", "slump", "decline", "fire",
    "ban", "suspend", "dispute", "tax demand", "show cause", "crash", "war", "recession", "tariff"
]

BLOCKED_SOURCES = ["upstox", "groww", "angelone", "5paisa", "zerodha", "icicidirect", "hdfcsec"]


def get_secret_safe(key: str, default: str = "") -> str:
    try:
        if key in st.secrets:
            val = st.secrets.get(key, default)
            return str(val).strip() if val is not None else default
    except Exception:
        pass
    return default


def load_store():
    data = {
        "client_id": get_secret_safe("FYERS_CLIENT_ID", ""),
        "secret_key": get_secret_safe("FYERS_SECRET_KEY", ""),
        "redirect_uri": get_secret_safe("FYERS_REDIRECT_URI", DEFAULT_REDIRECT_URI) or DEFAULT_REDIRECT_URI,
        "access_token": get_secret_safe("FYERS_ACCESS_TOKEN", ""),
        "token_date": get_secret_safe("FYERS_TOKEN_DATE", ""),
        "token_created_at": "",
        "telegram_bot_token": get_secret_safe("TELEGRAM_BOT_TOKEN", ""),
        "telegram_chat_id": get_secret_safe("TELEGRAM_CHAT_ID", ""),
    }
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                for k in [
                    "client_id", "secret_key", "redirect_uri",
                    "access_token", "token_date", "token_created_at",
                    "telegram_bot_token", "telegram_chat_id"
                ]:
                    if saved.get(k):
                        data[k] = str(saved[k]).strip()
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
    token_created_at=None,
):
    existing = load_store()
    created_ts = (
        token_created_at
        if token_created_at is not None
        else existing.get("token_created_at", "")
    )
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "client_id": (client_id or "").strip(),
            "secret_key": (secret_key or "").strip(),
            "redirect_uri": (redirect_uri or DEFAULT_REDIRECT_URI).strip(),
            "access_token": (access_token or "").strip(),
            "token_date": (token_date or "").strip(),
            "token_created_at": (created_ts or "").strip(),
            "telegram_bot_token": (
                telegram_bot_token if telegram_bot_token is not None else existing.get("telegram_bot_token", "")
            ).strip(),
            "telegram_chat_id": (
                telegram_chat_id if telegram_chat_id is not None else existing.get("telegram_chat_id", "")
            ).strip(),
        }, f)


def is_fyers_token_active(store_data: dict) -> tuple[bool, str]:
    """
    Fyers चा access token दररोज सकाळी 6:30 AM IST ला expire होतो.
    टोकन आजच्या ट्रेडिंग सायकलमधील आहे का ते तपासते.
    """
    token = (store_data.get("access_token") or "").strip()
    cid = (store_data.get("client_id") or "").strip()
    if not token or not cid:
        return False, "Access Token किंवा Client ID सेट केलेला नाही."

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    today_630 = now_ist.replace(hour=6, minute=30, second=0, microsecond=0)

    created_raw = (store_data.get("token_created_at") or "").strip()
    if created_raw:
        try:
            dt_created = datetime.fromisoformat(created_raw)
            if dt_created.tzinfo is None:
                dt_created = dt_created.replace(tzinfo=IST)
            else:
                dt_created = dt_created.astimezone(IST)

            if now_ist >= today_630 and dt_created < today_630:
                return False, "हा टोकन सकाळी 6:30 AM IST पूर्वीचा असल्याने expire झाला आहे. कृपया नवीन लॉगिन करा."
            if now_ist < today_630:
                yesterday_630 = today_630 - timedelta(days=1)
                if dt_created < yesterday_630:
                    return False, "मागील दिवसाचा टोकन expire झाला आहे. कृपया नवीन लॉगिन करा."
            return True, f"सक्रिय टोकन (वेळ: {dt_created.strftime('%d-%b %I:%M %p IST')})"
        except Exception:
            pass

    token_date = (store_data.get("token_date") or "").strip()
    if token_date == today_str:
        return True, f"आजचा ({today_str}) Access Token सेव्ह आहे."
    return False, "आजचा Access Token तयार नाही."


def get_fyers_client(client_id: str, access_token: str):
    cid = (client_id or "").strip()
    tok = (access_token or "").strip()
    if not cid or not tok:
        return None
    log_dir = "/tmp" if os.path.isdir("/tmp") else ""
    return fyersModel.FyersModel(
        client_id=cid,
        is_async=False,
        token=tok,
        log_path=log_dir,
    )


def load_oi_history():
    today_s = datetime.now(IST).strftime("%Y-%m-%d")
    if os.path.exists(OI_HISTORY_FILE):
        try:
            with open(OI_HISTORY_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if saved.get("date") == today_s:
                    return saved
        except Exception:
            pass
    return {"date": today_s, "last_slot": "", "snapshots": {}}


def save_oi_history(history_data):
    with open(OI_HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history_data, f)


def send_telegram_alert(message_text, bot_token="", chat_id=""):
    if not bot_token or not chat_id:
        st.warning("⚠️ Telegram Bot Token किंवा Chat ID सेट केलेला नाही. वर Settings मध्ये सेव्ह करा.")
        return False
    try:
        url = f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage"
        chunks = [message_text[i:i + 3900] for i in range(0, len(message_text), 3900)]
        all_ok = True
        for chunk in chunks:
            payload = {
                "chat_id": chat_id.strip(),
                "text": chunk,
                "disable_web_page_preview": True
            }
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code != 200:
                all_ok = False
                st.error(f"Telegram API त्रुटी: {resp.text}")
        return all_ok
    except Exception as e:
        st.error(f"Telegram अलर्ट पाठवताना एरर: {e}")
        return False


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


@st.cache_data(ttl=900)
def fetch_general_market_news(category="National"):
    queries_map = {
        "National (India Market & Economy)": "India stock market Nifty Sensex RBI economy news",
        "International (Global Market, US Fed, Geopolitics)": "US stock market Fed global economy crude oil geopolitics news",
        "Sector & Corporate Breaking News": "Indian corporate earnings merger SEBI order wins news",
    }
    search_term = queries_map.get(category, "India stock market news")
    try:
        query = urllib.parse.quote(f"{search_term} -upstox -groww -angelone")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=8)
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.content)
        items = root.findall(".//item")[:15]
        news_list = []
        for item in items:
            raw_title = item.find("title").text if item.find("title") is not None else ""
            rss_link = item.find("link").text if item.find("link") is not None else ""
            pub_raw = item.find("pubDate").text if item.find("pubDate") is not None else ""
            source_el = item.find("source")
            source_name = source_el.text.strip() if (source_el is not None and source_el.text) else "News"

            if not raw_title:
                continue
            combined_check = f"{raw_title} {source_name} {rss_link}".lower()
            if any(b in combined_check for b in BLOCKED_SOURCES):
                continue

            sentiment_label, _ = classify_headline_sentiment(raw_title)
            eng_link, mar_link = build_readable_links(raw_title, source_name, rss_link)

            pub_ist_str = pub_raw
            if pub_raw:
                try:
                    dt_pub = parsedate_to_datetime(pub_raw).astimezone(IST)
                    pub_ist_str = dt_pub.strftime("%d-%b-%Y %I:%M %p IST")
                except Exception:
                    pass

            news_list.append({
                "Category": category.split(" ")[0],
                "Sentiment": sentiment_label,
                "Headline": raw_title,
                "Source": source_name,
                "Published_IST": pub_ist_str,
                "English_News": eng_link,
                "Marathi_News": mar_link,
            })
        return news_list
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
    if fyers is None:
        return pd.DataFrame()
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
    if isinstance(res, dict) and res.get("s") == "ok" and "candles" in res and len(res["candles"]) > 0:
        df = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
        return df
    return pd.DataFrame()


def fetch_fyers_history_df(fyers, symbol, resolution="D", days_back=240):
    return get_candles(fyers, symbol, resolution, days_back)


def is_after_945_ist(now_dt=None):
    """
    सकाळी 9:45 IST नंतरच Change in OI (CIO) तपासण्याची परवानगी देतो.
    """
    if now_dt is None:
        now_dt = datetime.now(IST)
    market_cio_start = now_dt.replace(hour=9, minute=45, second=0, microsecond=0)
    return now_dt >= market_cio_start


def compute_cio_bull_bear_pct(ce_cio, pe_cio):
    """
    फक्त Change in Open Interest (CIO) वरून किती % Bullish किंवा Bearish आहे हे मोजते.
    तत्त्व:
    - Put Writing (+PE CIO) आणि Call Unwinding (-CE CIO) -> Bullish ताकद
    - Call Writing (+CE CIO) आणि Put Unwinding (-PE CIO) -> Bearish ताकद
    """
    bull_force = max(pe_cio, 0) + max(-ce_cio, 0)
    bear_force = max(ce_cio, 0) + max(-pe_cio, 0)
    total_force = bull_force + bear_force

    if total_force <= 0:
        return 50.0, 50.0, "🟡 Neutral (0% CIO बदल)"

    bull_pct = round((bull_force / total_force) * 100, 1)
    bear_pct = round((bear_force / total_force) * 100, 1)

    if bull_pct > bear_pct:
        if bull_pct >= 70:
            label = f"🟢 Strong Bullish ({bull_pct}%)"
        else:
            label = f"🟢 Bullish ({bull_pct}%)"
    elif bear_pct > bull_pct:
        if bear_pct >= 70:
            label = f"🔴 Strong Bearish ({bear_pct}%)"
        else:
            label = f"🔴 Bearish ({bear_pct}%)"
    else:
        label = "🟡 Sideways (50% / 50%)"

    return bull_pct, bear_pct, label


def analyze_index_cio(fyers, index_name, fyers_symbol, prev_snap=None, strike_count=10):
    """
    Nifty, BankNifty, Sensex साठी फक्त Change in Open Interest (oich / CIO) ट्रॅक करते,
    मागील 15 मिनिटांच्या snapshot सोबत तुलना (15m CIO Delta) करते आणि Bullish / Bearish % काढते.
    """
    if fyers is None:
        return {
            "Index": index_name,
            "Error": "API प्रतिसाद त्रुटी: Please provide valid token (Client ID किंवा Access Token रिकामे आहे).",
        }
    try:
        res = fyers.optionchain(data={"symbol": fyers_symbol, "strikecount": strike_count, "timestamp": ""})
        if not isinstance(res, dict) or res.get("s") != "ok" or "data" not in res:
            msg = res.get("message", res) if isinstance(res, dict) else str(res)
            if "token" in str(msg).lower() or "auth" in str(msg).lower():
                return {
                    "Index": index_name,
                    "Error": f"API प्रतिसाद त्रुटी: {msg} — कृपया वर Settings मधून आजचा नवीन Access Token जनरेट करा.",
                }
            return {"Index": index_name, "Error": f"API प्रतिसाद त्रुटी: {msg}"}

        oc_data = res["data"]
        options_chain = oc_data.get("optionsChain", [])
        if not options_chain:
            return {"Index": index_name, "Error": "Option Chain डेटा रिकामा आहे."}

        spot_price = 0.0
        total_ce_cio = 0
        total_pe_cio = 0
        strike_rows = []

        for item in options_chain:
            opt_type = item.get("option_type", "")
            strike = item.get("strike_price", 0)
            ltp = float(item.get("ltp", 0) or 0)
            oich = int(item.get("oich", 0) or 0)

            if opt_type == "" and strike == -1:
                spot_price = ltp
                continue

            if opt_type == "CE":
                total_ce_cio += oich
            elif opt_type == "PE":
                total_pe_cio += oich

            if strike and strike > 0:
                strike_rows.append({
                    "Strike": strike,
                    "Type": opt_type,
                    "LTP": round(ltp, 2),
                    "Chg_in_OI": oich
                })

        if spot_price == 0.0 and "indiavixData" in oc_data:
            spot_price = float(oc_data.get("indiavixData", {}).get("ltp", 0) or 0)

        net_cio_diff = total_pe_cio - total_ce_cio
        bull_pct, bear_pct, signal = compute_cio_bull_bear_pct(total_ce_cio, total_pe_cio)

        if prev_snap:
            prev_ce_cio = int(prev_snap.get("ce_cio", 0))
            prev_pe_cio = int(prev_snap.get("pe_cio", 0))
            prev_bull_pct = float(prev_snap.get("bull_pct", 50.0))
            prev_time = prev_snap.get("time", "-")

            delta_ce_15m = total_ce_cio - prev_ce_cio
            delta_pe_15m = total_pe_cio - prev_pe_cio
            _, _, delta_15m_sig = compute_cio_bull_bear_pct(delta_ce_15m, delta_pe_15m)
            bull_pct_shift = round(bull_pct - prev_bull_pct, 1)
        else:
            prev_time = "पहिली नोंद"
            delta_ce_15m = 0
            delta_pe_15m = 0
            delta_15m_sig = "पहिला बेसलाईन डेटा"
            bull_pct_shift = 0.0

        df_strikes = pd.DataFrame(strike_rows)
        pivoted_df = pd.DataFrame()
        if not df_strikes.empty:
            ce_df = df_strikes[df_strikes["Type"] == "CE"][["Strike", "LTP", "Chg_in_OI"]].rename(
                columns={"LTP": "CE_LTP", "Chg_in_OI": "CE_Chg_in_OI"}
            )
            pe_df = df_strikes[df_strikes["Type"] == "PE"][["Strike", "LTP", "Chg_in_OI"]].rename(
                columns={"LTP": "PE_LTP", "Chg_in_OI": "PE_Chg_in_OI"}
            )
            pivoted_df = pd.merge(ce_df, pe_df, on="Strike", how="outer").sort_values("Strike").reset_index(drop=True)

        return {
            "Index": index_name,
            "Spot": round(spot_price, 2),
            "Signal": signal,
            "Bullish_Pct": bull_pct,
            "Bearish_Pct": bear_pct,
            "CE_Chg_OI": total_ce_cio,
            "PE_Chg_OI": total_pe_cio,
            "Net_CIO_Diff (PE-CE)": net_cio_diff,
            "Prev_Check_Time": prev_time,
            "15m_CE_CIO_Change": delta_ce_15m,
            "15m_PE_CIO_Change": delta_pe_15m,
            "15m_Trend": delta_15m_sig,
            "Bull_Pct_Shift": bull_pct_shift,
            "Strike_Table": pivoted_df,
            "Error": None
        }
    except Exception as e:
        return {"Index": index_name, "Error": str(e)}


def load_eod_tech_history() -> dict:
    if os.path.exists(EOD_TECH_HISTORY_FILE):
        try:
            with open(EOD_TECH_HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def save_eod_tech_history(history_dict: dict):
    with open(EOD_TECH_HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history_dict, f, ensure_ascii=False, indent=2)


def is_after_market_close_ist(now_dt=None) -> tuple[bool, str]:
    """
    भारतीय शेअर बाजार बंद झाल्यानंतर (3:30 PM IST नंतर) EOD टेक्निकल एनालिसिस अपडेटसाठी तपासणी.
    """
    if now_dt is None:
        now_dt = datetime.now(IST)
    market_close = now_dt.replace(hour=15, minute=30, second=0, microsecond=0)
    if now_dt.weekday() >= 5:
        return True, f"वीकेंड ({now_dt.strftime('%A')}) — शेवटच्या ट्रेडिंग सत्राचा EOD डेटा उपलब्ध आहे."
    if now_dt >= market_close:
        return True, f"मार्केट बंद झाले आहे ({now_dt.strftime('%I:%M %p IST')}) — आजचा अंतिम EOD अपडेट तयार आहे."
    return False, f"सध्या मार्केट सुरू आहे ({now_dt.strftime('%I:%M %p IST')}). मार्केट बंद झाल्यानंतर (3:30 PM IST नंतर) आजचा अंतिम अपडेट उपलब्ध होईल."


def compute_eod_technical_profile(symbol: str, sector: str, df_d: pd.DataFrame, min_move_pct: float = 2.5) -> dict | None:
    """
    मार्केट बंद झाल्यानंतर (EOD) स्ट्राँग Bullish किंवा Bearish मुव्हमेंट केलेल्या स्टॉकचे
    संपूर्ण टेक्निकल पॅरामीटर्स (RSI, EMA 20/50/200, MACD, ADX, ATR%, Bollinger, Volume Ratio, Body%, Breakout) मोजते.
    """
    if df_d is None or len(df_d) < 35:
        return None

    df = df_d.copy().reset_index(drop=True)
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    open_p = df["open"].astype(float)
    vol = df["volume"].astype(float)

    c_last = float(close.iloc[-1])
    c_prev = float(close.iloc[-2])
    o_last = float(open_p.iloc[-1])
    h_last = float(high.iloc[-1])
    l_last = float(low.iloc[-1])
    v_last = float(vol.iloc[-1])

    if c_prev <= 0 or c_last <= 0:
        return None

    pct_change = round(((c_last - c_prev) / c_prev) * 100.0, 2)
    if abs(pct_change) < min_move_pct:
        return None

    direction = "🟢 Strong Bullish" if pct_change > 0 else "🔴 Strong Bearish"
    is_bull = pct_change > 0

    # 1. Volume Ratio (vs 20D Avg & Prev Day)
    avg_vol_20 = float(vol.iloc[-21:-1].mean()) if len(vol) >= 21 else float(vol.iloc[:-1].mean())
    vol_ratio_20d = round(v_last / avg_vol_20, 2) if avg_vol_20 > 0 else 0.0
    v_prev = float(vol.iloc[-2])
    vol_vs_prev = round(v_last / v_prev, 2) if v_prev > 0 else 0.0

    # 2. Candle Body % & Close Position in Day Range
    day_range = h_last - l_last
    body_pct = round((abs(c_last - o_last) / day_range) * 100.0, 1) if day_range > 0 else 0.0
    if is_bull:
        close_loc_pct = round(((c_last - l_last) / day_range) * 100.0, 1) if day_range > 0 else 50.0
    else:
        close_loc_pct = round(((h_last - c_last) / day_range) * 100.0, 1) if day_range > 0 else 50.0

    # 3. RSI (14) - Wilder's Smoothing
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi_series = 100.0 - (100.0 / (1.0 + rs))
    rsi_14 = round(float(rsi_series.iloc[-1]), 1) if pd.notna(rsi_series.iloc[-1]) else 50.0

    # 4. EMAs (20, 50, 200)
    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    ema200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1]) if len(close) >= 100 else ema50

    if c_last > ema20 > ema50:
        ema_status = "Above EMA20 & EMA50 (Uptrend)"
    elif c_last < ema20 < ema50:
        ema_status = "Below EMA20 & EMA50 (Downtrend)"
    elif c_last > ema20:
        ema_status = "Above EMA20"
    else:
        ema_status = "Below EMA20"

    dist_ema20_pct = round(((c_last - ema20) / ema20) * 100.0, 2) if ema20 > 0 else 0.0

    # 5. MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    macd_hist = macd_line - signal_line
    macd_val = round(float(macd_line.iloc[-1]), 2)
    sig_val = round(float(signal_line.iloc[-1]), 2)
    hist_val = round(float(macd_hist.iloc[-1]), 2)
    hist_prev = round(float(macd_hist.iloc[-2]), 2)
    if macd_val > sig_val and hist_val > hist_prev:
        macd_status = "Bullish Crossover / Expanding"
    elif macd_val < sig_val and hist_val < hist_prev:
        macd_status = "Bearish Crossover / Expanding"
    elif macd_val > sig_val:
        macd_status = "Above Signal"
    else:
        macd_status = "Below Signal"

    # 6. ATR (14) & ATR %
    prev_close_s = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close_s).abs(),
        (low - prev_close_s).abs()
    ], axis=1).max(axis=1)
    atr_14 = float(tr.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean().iloc[-1])
    atr_pct = round((atr_14 / c_last) * 100.0, 2) if c_last > 0 else 0.0
    move_vs_atr = round(abs(c_last - c_prev) / atr_14, 2) if atr_14 > 0 else 0.0

    # 7. ADX (14) - Trend Strength
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    atr_sm = tr.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    plus_di = 100.0 * (plus_dm.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean() / atr_sm.replace(0, float("nan")))
    minus_di = 100.0 * (minus_dm.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean() / atr_sm.replace(0, float("nan")))
    dx = (100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, float("nan")))
    adx_series = dx.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    adx_14 = round(float(adx_series.iloc[-1]), 1) if pd.notna(adx_series.iloc[-1]) else 20.0

    # 8. Bollinger Bands (20, 2) Breakout Check
    bb_mid = close.rolling(20).mean().iloc[-1]
    bb_std = close.rolling(20).std().iloc[-1]
    bb_upper = float(bb_mid + 2 * bb_std) if pd.notna(bb_std) else c_last
    bb_lower = float(bb_mid - 2 * bb_std) if pd.notna(bb_std) else c_last
    if c_last > bb_upper:
        bb_status = "Upper BB Breakout"
    elif c_last < bb_lower:
        bb_status = "Lower BB Breakdown"
    else:
        bb_status = "Inside BB"

    # 9. 20-Day High/Low Breakout Check
    prev_20_high = float(high.iloc[-21:-1].max()) if len(high) >= 21 else float(high.iloc[:-1].max())
    prev_20_low = float(low.iloc[-21:-1].min()) if len(low) >= 21 else float(low.iloc[:-1].min())
    if is_bull and c_last > prev_20_high:
        level_break = "20D High Breakout"
    elif (not is_bull) and c_last < prev_20_low:
        level_break = "20D Low Breakdown"
    else:
        level_break = "Range Move"

    # 10. Exact Parameter Fingerprint (कोणत्या अचूक पॅरामीटर्समुळे ही मुव्ह झाली)
    matched_params = []
    if vol_ratio_20d >= 2.0:
        matched_params.append(f"HighVol({vol_ratio_20d}x)")
    elif vol_ratio_20d >= 1.3:
        matched_params.append(f"Vol>{vol_ratio_20d}x")
    if is_bull and rsi_14 >= 60:
        matched_params.append(f"RSI({rsi_14})>60")
    elif (not is_bull) and rsi_14 <= 40:
        matched_params.append(f"RSI({rsi_14})<40")
    if adx_14 >= 25:
        matched_params.append(f"ADX({adx_14})>25")
    if body_pct >= 65:
        matched_params.append(f"StrongBody({body_pct}%)")
    if move_vs_atr >= 1.5:
        matched_params.append(f"Move={move_vs_atr}xATR")
    if level_break != "Range Move":
        matched_params.append(level_break)
    if bb_status != "Inside BB":
        matched_params.append(bb_status)

    short_name = symbol.replace("NSE:", "").replace("-EQ", "")
    candle_date = df["datetime"].iloc[-1].strftime("%Y-%m-%d") if "datetime" in df.columns else datetime.now(IST).strftime("%Y-%m-%d")

    return {
        "Date": candle_date,
        "Direction": direction,
        "Stock": short_name,
        "Sector": sector,
        "Close": round(c_last, 2),
        "Chg_%": pct_change,
        "Vol_20D_x": vol_ratio_20d,
        "Vol_vs_Prev_x": vol_vs_prev,
        "RSI_14": rsi_14,
        "ADX_14": adx_14,
        "ATR_%": atr_pct,
        "Move_x_ATR": move_vs_atr,
        "Body_%": body_pct,
        "Close_Strength_%": close_loc_pct,
        "EMA_20": round(ema20, 2),
        "EMA_50": round(ema50, 2),
        "Dist_EMA20_%": dist_ema20_pct,
        "EMA_Trend": ema_status,
        "MACD_Hist": hist_val,
        "MACD_Signal": macd_status,
        "BB_Status": bb_status,
        "20D_Breakout": level_break,
        "Exact_Parameters": " | ".join(matched_params) if matched_params else f"Chg {pct_change}% | RSI {rsi_14}",
        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{urllib.parse.quote(short_name)}",
    }


def summarize_exact_winning_parameters(df_movers: pd.DataFrame) -> pd.DataFrame:
    """
    आजच्या किंवा ऐतिहासिक स्ट्राँग Bullish/Bearish स्टॉक्समधून सरासरी आणि किमान/कमाल
    एक्झॅक्ट टेक्निकल पॅरामीटर्स (Parameter Benchmark Table) तयार करते.
    """
    if df_movers is None or df_movers.empty:
        return pd.DataFrame()

    rows = []
    for label, sub in [
        ("🟢 Strong Bullish Stocks", df_movers[df_movers["Chg_%"] > 0]),
        ("🔴 Strong Bearish Stocks", df_movers[df_movers["Chg_%"] < 0]),
    ]:
        if sub.empty:
            continue
        rows.append({
            "Category": label,
            "Stock_Count": len(sub),
            "Avg_Move_%": f"{sub['Chg_%'].mean():+.2f}%",
            "Optimal_RSI_Range": f"{sub['RSI_14'].quantile(0.25):.1f} - {sub['RSI_14'].quantile(0.75):.1f} (Avg: {sub['RSI_14'].mean():.1f})",
            "Min_Vol_Spike (20D)": f"Median: {sub['Vol_20D_x'].median():.2f}x (P25: {sub['Vol_20D_x'].quantile(0.25):.2f}x)",
            "Optimal_ADX_14": f"Avg: {sub['ADX_14'].mean():.1f} (Min P25: {sub['ADX_14'].quantile(0.25):.1f})",
            "Candle_Body_%": f"Avg: {sub['Body_%'].mean():.1f}%",
            "Move_vs_ATR": f"Avg: {sub['Move_x_ATR'].mean():.2f}x ATR",
            "20D_Breakout_%": f"{round((sub['20D_Breakout'] != 'Range Move').mean() * 100, 1)}% स्टॉक्समध्ये",
            "BB_Breakout_%": f"{round((sub['BB_Status'] != 'Inside BB').mean() * 100, 1)}% स्टॉक्समध्ये",
        })
    return pd.DataFrame(rows)


def get_prev_and_today_ohlcv(df):
    if df is None or len(df) < 2:
        return {}
    prev_c = df.iloc[-2]
    curr_c = df.iloc[-1]

    prev_o = round(float(prev_c["open"]), 2)
    prev_h = round(float(prev_c["high"]), 2)
    prev_l = round(float(prev_c["low"]), 2)
    prev_cl = round(float(prev_c["close"]), 2)
    prev_v = int(prev_c["volume"])
    curr_v = int(curr_c["volume"])
    vol_vs_prev = round(curr_v / prev_v, 2) if prev_v > 0 else 0.0

    return {
        "Prev_Open": prev_o,
        "Prev_High": prev_h,
        "Prev_Low": prev_l,
        "Prev_Close": prev_cl,
        "Prev_Vol": prev_v,
        "Today_Vol": curr_v,
        "Vol_vs_PrevDay": f"{vol_vs_prev}x",
        "vol_vs_prev_num": vol_vs_prev
    }


def evaluate_nifty500_stock(
    symbol,
    df,
    min_price=50.0,
    max_price=50000.0,
    min_vol_ratio=1.5,
    min_prev_vol_ratio=0.5,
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

    ohlcv_info = get_prev_and_today_ohlcv(df)
    if not ohlcv_info:
        return None

    if ohlcv_info["vol_vs_prev_num"] < min_prev_vol_ratio:
        return None

    avg_vol = float(df["volume"].iloc[-21:-1].mean())
    vol_ratio = round(vol_last / avg_vol, 2) if avg_vol > 0 else 0.0
    if vol_ratio < min_vol_ratio:
        return None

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
        "Prev_Open": ohlcv_info["Prev_Open"],
        "Prev_High": ohlcv_info["Prev_High"],
        "Prev_Low": ohlcv_info["Prev_Low"],
        "Prev_Close": ohlcv_info["Prev_Close"],
        "Prev_Vol": ohlcv_info["Prev_Vol"],
        "Today_Vol": ohlcv_info["Today_Vol"],
        "Vol_vs_PrevDay": ohlcv_info["Vol_vs_PrevDay"],
        "Vol_20D_Avg_x": vol_ratio,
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
is_today_valid, token_status_msg = is_fyers_token_active(store)

if is_today_valid:
    st.success(f"✅ {token_status_msg}")
else:
    st.warning(f"⚠️ {token_status_msg} खालील १-क्लिक लॉगिन लिंकवरून नवीन टोकन जनरेट करा:")

with st.expander("🔑 Fyers Daily Auto-Login & Telegram Alert Settings", expanded=not is_today_valid):
    col_api1, col_api2 = st.columns(2)
    with col_api1:
        st.markdown("#### Fyers API Settings")
        client_id = st.text_input("Fyers App ID (Client ID)", value=store["client_id"], type="password")
        secret_key = st.text_input("Fyers Secret Key", value=store["secret_key"], type="password")
        redirect_uri = st.text_input("Redirect URI", value=store["redirect_uri"] or DEFAULT_REDIRECT_URI)

    with col_api2:
        st.markdown("#### 📲 Telegram Auto-Alert Settings")
        tg_bot_token = st.text_input("Telegram Bot Token", value=store.get("telegram_bot_token", ""), type="password")
        tg_chat_id = st.text_input("Telegram Chat ID (उदा. 123456789 किंवा -100...)", value=store.get("telegram_chat_id", ""))
        auto_tg_send = st.checkbox("स्कॅन पूर्ण होताच ऑटोमॅटिक Telegram अलर्ट पाठवा", value=True)

    c_save, c_test = st.columns(2)
    with c_save:
        if st.button("💾 Fyers व Telegram माहिती सेव्ह करा"):
            save_store(
                client_id, secret_key, redirect_uri,
                store["access_token"], store["token_date"],
                tg_bot_token, tg_chat_id
            )
            st.success("API व Telegram माहिती सेव्ह झाली!")
            st.rerun()
    with c_test:
        if st.button("📨 Telegram टेस्ट मेसेज पाठवा"):
            now_ist_lbl = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
            ok = send_telegram_alert(
                f"✅ Bharat Market Bot कनेक्ट झाले आहे!\nवेळ: {now_ist_lbl}",
                bot_token=tg_bot_token,
                chat_id=tg_chat_id
            )
            if ok:
                st.success("🎉 Telegram वर टेस्ट मेसेज यशस्वीरित्या गेला!")

    st.divider()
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

            c_gen_tok, c_verify_tok = st.columns(2)
            with c_gen_tok:
                if st.button("⚡ Access Token Automatic मिळवा आणि सेव्ह करा"):
                    if not redirect_or_code.strip():
                        st.error("कृपया लॉगिननंतरची Redirect URL किंवा auth_code पेस्ट करा.")
                    else:
                        clean_code = extract_auth_code(redirect_or_code)
                        session.set_token(clean_code)
                        res = session.generate_token()
                        new_token = (res.get("access_token", "") if isinstance(res, dict) else "").strip()
                        if new_token:
                            now_iso = datetime.now(IST).isoformat()
                            save_store(
                                client_id, secret_key, redirect_uri,
                                new_token, today_str,
                                tg_bot_token, tg_chat_id,
                                token_created_at=now_iso
                            )
                            st.success("🎉 Access Token यशस्वीरित्या तयार होऊन सेव्ह झाला आहे!")
                            st.rerun()
                        else:
                            st.error(f"टोकन मिळाला नाही. Fyers प्रतिसाद: {res}")

            with c_verify_tok:
                if st.button("🩺 सद्य Token तपासा (Verify Token)"):
                    latest_s = load_store()
                    f_test = get_fyers_client(latest_s.get("client_id", ""), latest_s.get("access_token", ""))
                    if f_test is None:
                        st.error("❌ Client ID किंवा Access Token रिकामा आहे.")
                    else:
                        prof = f_test.get_profile()
                        if isinstance(prof, dict) and prof.get("s") == "ok":
                            user_name = prof.get("data", {}).get("name", "Fyers User")
                            st.success(f"✅ Token पूर्णपणे वैध आहे! खाते: {user_name}")
                        else:
                            st.error(f"❌ Token अवैध किंवा expire झाले आहे: {prof}")
        except Exception as e:
            st.error(f"लॉगिन लिंक तयार करताना एरर: {e}")
    else:
        st.info("लॉगिन लिंक दिसण्यासाठी वर तुमचा Client ID आणि Secret Key टाका.")


stock_list = load_stock_universe("fno_stocks.csv")
st.caption(f"एकूण F&O स्टॉक्स: {len(stock_list)}")

tab_oi, tab_candle, tab_n500, tab_eod_tech, tab_news = st.tabs([
    "📊 1. Index CIO 15m Tracker (Nifty/BNF/Sensex)",
    "🕯️ 2. 1D Candlestick + 5m Confirmation",
    "🎯 3. Nifty 500 Exact Screener",
    "📈 4. Daily EOD Strong Movers & Exact Technical Parameters",
    "📰 5. Daily National, International & Weekend News",
])

# ==========================================
# TAB 1: NIFTY, BANKNIFTY, SENSEX CHANGE IN OI (CIO) - 9:45 AM नंतर दर 15 मिनिटांनी
# ==========================================
def run_index_cio_cycle(strike_range, tg_bot_token, tg_chat_id, auto_tg_send, is_auto_mode=False):
    now_ist = datetime.now(IST)
    current_time_str = now_ist.strftime("%I:%M:%S %p IST")

    if not is_after_945_ist(now_ist):
        st.warning(
            f"⏳ सध्याची वेळ **{current_time_str}** आहे. "
            "सकाळी **9:45 AM IST** नंतरच अचूक Change in Open Interest (CIO) डेटा मिळतो, त्यामुळे 9:45 नंतर तपासणी सुरू होईल."
        )
        return

    current_store = load_store()
    tok_ok, tok_msg = is_fyers_token_active(current_store)
    active_token = current_store.get("access_token", "").strip()
    active_cid = current_store.get("client_id", "").strip()
    eff_tg_token = (tg_bot_token or current_store.get("telegram_bot_token", "")).strip()
    eff_tg_chat = (tg_chat_id or current_store.get("telegram_chat_id", "")).strip()

    if not tok_ok or not active_token or not active_cid:
        st.warning(f"⚠️ {tok_msg} कृपया वर जाऊन Fyers लॉगिन करा आणि आजचा Access Token जनरेट करा.")
        return

    fyers_oi = get_fyers_client(active_cid, active_token)
    indices_to_check = [
        ("NIFTY 50", "NSE:NIFTY50-INDEX"),
        ("BANKNIFTY", "NSE:NIFTYBANK-INDEX"),
        ("SENSEX", "BSE:SENSEX-INDEX"),
    ]

    oi_hist = load_oi_history()
    prev_snapshots = oi_hist.get("snapshots", {})
    new_snapshots = {}

    summary_rows = []
    detailed_results = []

    with st.spinner("Nifty, BankNifty आणि Sensex चा Change in Open Interest (CIO) डेटा तपासत आहे..."):
        for idx_name, idx_sym in indices_to_check:
            prev_snap = prev_snapshots.get(idx_name)
            res_oi = analyze_index_cio(fyers_oi, idx_name, idx_sym, prev_snap=prev_snap, strike_count=strike_range)
            detailed_results.append(res_oi)
            if not res_oi.get("Error"):
                new_snapshots[idx_name] = {
                    "time": now_ist.strftime("%H:%M"),
                    "ce_cio": res_oi["CE_Chg_OI"],
                    "pe_cio": res_oi["PE_Chg_OI"],
                    "bull_pct": res_oi["Bullish_Pct"],
                    "bear_pct": res_oi["Bearish_Pct"],
                }
                shift_str = f"{res_oi['Bull_Pct_Shift']:+.1f}%" if prev_snap else "बेसलाईन"
                summary_rows.append({
                    "Index": res_oi["Index"],
                    "Spot": res_oi["Spot"],
                    "CIO_Direction": res_oi["Signal"],
                    "Bullish_%": f"{res_oi['Bullish_Pct']}%",
                    "Bearish_%": f"{res_oi['Bearish_Pct']}%",
                    "Call_CIO (CE)": f"{res_oi['CE_Chg_OI']:,}",
                    "Put_CIO (PE)": f"{res_oi['PE_Chg_OI']:,}",
                    "15m_CE_Delta": f"{res_oi['15m_CE_CIO_Change']:+,}",
                    "15m_PE_Delta": f"{res_oi['15m_PE_CIO_Change']:+,}",
                    "15m_Trend": res_oi["15m_Trend"],
                    "Bull_%_Change": shift_str,
                })
            time.sleep(0.25)

    if new_snapshots:
        oi_hist["last_slot"] = now_ist.strftime("%H:%M")
        oi_hist["snapshots"] = new_snapshots
        save_oi_history(oi_hist)

    if summary_rows:
        st.caption(f"🕒 शेवटचे अपडेट: **{current_time_str}** (फक्त Change in Open Interest विश्लेषण)")
        st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

        if auto_tg_send:
            mode_tag = "⏱️ AUTO 15m" if is_auto_mode else "🔄 MANUAL"
            tg_lines = [f"📊 INDEX CHANGE IN OI ({mode_tag} | {now_ist.strftime('%d-%b %I:%M %p')} IST)\n"]
            for r in summary_rows:
                tg_lines.append(
                    f"• {r['Index']} (Spot: {r['Spot']})\n"
                    f"  स्थिती: {r['CIO_Direction']} (Bull: {r['Bullish_%']} | Bear: {r['Bearish_%']})\n"
                    f"  एकूण CIO -> CE: {r['Call_CIO (CE)']} | PE: {r['Put_CIO (PE)']}\n"
                    f"  मागील 15m बदल -> CE: {r['15m_CE_Delta']} | PE: {r['15m_PE_Delta']} ({r['15m_Trend']})\n"
                )
            if send_telegram_alert("\n".join(tg_lines), eff_tg_token, eff_tg_chat):
                st.toast("📲 Index CIO 15m अलर्ट Telegram वर पाठवला!")

    cols_idx = st.columns(3)
    for col_box, item in zip(cols_idx, detailed_results):
        with col_box:
            st.markdown(f"### {item['Index']}")
            if item.get("Error"):
                st.error(item["Error"])
            else:
                st.metric(label="Spot LTP", value=item["Spot"])
                if item["Bullish_Pct"] > item["Bearish_Pct"]:
                    st.success(f"{item['Signal']}  \n🟢 Bullish: **{item['Bullish_Pct']}%** | 🔴 Bearish: **{item['Bearish_Pct']}%**")
                elif item["Bearish_Pct"] > item["Bullish_Pct"]:
                    st.error(f"{item['Signal']}  \n🔴 Bearish: **{item['Bearish_Pct']}%** | 🟢 Bullish: **{item['Bullish_Pct']}%**")
                else:
                    st.warning(f"{item['Signal']}  \nBullish: **50%** | Bearish: **50%**")

                st.progress(min(max(int(item["Bullish_Pct"]), 0), 100), text=f"Bullish ताकद: {item['Bullish_Pct']}% vs Bearish: {item['Bearish_Pct']}%")
                st.write(f"**Call Change in OI (CE CIO):** `{item['CE_Chg_OI']:,}`")
                st.write(f"**Put Change in OI (PE CIO):** `{item['PE_Chg_OI']:,}`")
                st.write(f"**मागील तपासणी ({item['Prev_Check_Time']}):**")
                st.write(f"↳ 15m CE CIO बदल: `{item['15m_CE_CIO_Change']:+,}` | 15m PE CIO बदल: `{item['15m_PE_CIO_Change']:+,}`")
                st.write(f"↳ 15m दिशा: **{item['15m_Trend']}**")

    st.divider()
    st.subheader("📋 Strike-wise Change in OI (CIO) तपशील")
    for item in detailed_results:
        if not item.get("Error") and not item["Strike_Table"].empty:
            with st.expander(f"{item['Index']} — Strike-wise CE/PE Change in OI पहा", expanded=False):
                st.dataframe(item["Strike_Table"], use_container_width=True, hide_index=True)


with tab_oi:
    st.subheader("📊 Nifty, BankNifty आणि Sensex — Change in Open Interest (CIO) 15-Min Auto Tracker")
    st.markdown(
        "**नियम व संकल्पना:** हा टॅब **फक्त Change in Open Interest (CIO)** मोजतो आणि किती **% Bullish** किंवा **% Bearish** ताकद आहे हे दाखवतो. "
        "सकाळी **9:45 AM IST** नंतरच अचूक CIO मिळत असल्याने 9:45 पासून दर १५ मिनिटांनी ऑटो-ट्रॅकिंग आणि Telegram अलर्ट कार्यरत राहतो."
    )

    c_oi1, c_oi2, c_oi3 = st.columns(3)
    with c_oi1:
        strike_range = st.slider("ATM च्या वर-खाली Strikes", min_value=5, max_value=20, value=10, step=1)
    with c_oi2:
        auto_15m_monitor = st.toggle("⏱️ दर 15 मिनिटांनी Auto-Scan & Telegram Alert चालू ठेवा (9:45 AM नंतर)", value=False)
    with c_oi3:
        if st.button("🗑️ आजचा 15m तुलना डेटा रीसेट करा"):
            if os.path.exists(OI_HISTORY_FILE):
                os.remove(OI_HISTORY_FILE)
            st.success("आजचा मागील तुलना डेटा रीसेट झाला!")
            st.rerun()

    if auto_15m_monitor:
        st.info("🟢 **Live 15-Minute Auto Monitor चालू आहे!** हा पेज उघडा ठेवल्यास दर १५ मिनिटांनी (900 सेकंदांनी) आपोआप CIO तपासला जाईल आणि Telegram वर अलर्ट येईल.")

        @st.fragment(run_every=900)
        def auto_cio_fragment():
            now_check = datetime.now(IST)
            market_end = now_check.replace(hour=15, minute=35, second=0, microsecond=0)
            if now_check > market_end:
                st.warning("🕒 आजचा मार्केट वेळ (3:35 PM IST) संपला आहे. उद्या सकाळी 9:45 AM नंतर पुन्हा तपासा.")
                return
            run_index_cio_cycle(strike_range, tg_bot_token, tg_chat_id, auto_tg_send, is_auto_mode=True)

        auto_cio_fragment()
    else:
        if st.button("🔄 आत्ताच Index Change in OI (CIO) तपासा", type="primary"):
            run_index_cio_cycle(strike_range, tg_bot_token, tg_chat_id, auto_tg_send, is_auto_mode=False)

# ==========================================
# TAB 2: 1D CANDLESTICK + 5m (PREV OHLCV + TODAY VOL)
# ==========================================
with tab_candle:
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        min_vol_mult = st.slider("1D किमान व्हॉल्यूम (20D सरासरीच्या पट)", 1.0, 3.0, 1.3, 0.1)
    with col2:
        min_prev_vol_mult_t1 = st.slider("आजचा Vol / कालचा Vol (किमान पट)", 0.2, 3.0, 0.8, 0.1)
    with col3:
        bias_filter = st.selectbox("दिशा निवडा (Direction)", ["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])
    with col4:
        scan_mode = st.selectbox("5m कन्फर्मेशन मोड", ["संपूर्ण दिवसभर (Full Last Session)", "फक्त शेवटच्या १० मिनिटांत (Live)"])

    if st.button("🚀 Candlestick स्कॅन सुरू करा"):
        current_store = load_store()
        tok_ok, tok_msg = is_fyers_token_active(current_store)
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not tok_ok or not active_token or not active_cid:
            st.warning(f"⚠️ {tok_msg} कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token जनरेट करा.")
        else:
            fyers = get_fyers_client(active_cid, active_token)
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
                        ohlcv_d = get_prev_and_today_ohlcv(df_d)
                        if not ohlcv_d or ohlcv_d["vol_vs_prev_num"] < min_prev_vol_mult_t1:
                            progress.progress((idx + 1) / len(stock_list))
                            continue

                        bias, pattern_name, rel_vol = detect_daily_candlestick(df_d, min_vol_mult=min_vol_mult)
                        if bias:
                            is_bull = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bullish") and bias == "Bullish"
                            is_bear = bias_filter in ("दोन्ही (Bullish & Bearish)", "फक्त Bearish") and bias == "Bearish"
                            if is_bull or is_bear:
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
                                        "Prev_Open": ohlcv_d["Prev_Open"],
                                        "Prev_High": ohlcv_d["Prev_High"],
                                        "Prev_Low": ohlcv_d["Prev_Low"],
                                        "Prev_Close": ohlcv_d["Prev_Close"],
                                        "Prev_Vol": ohlcv_d["Prev_Vol"],
                                        "Today_Vol": ohlcv_d["Today_Vol"],
                                        "Vol_vs_PrevDay": ohlcv_d["Vol_vs_PrevDay"],
                                        "1D_Vol_20D": f"{rel_vol}x",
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
                                        "Prev_Open": ohlcv_d["Prev_Open"],
                                        "Prev_High": ohlcv_d["Prev_High"],
                                        "Prev_Low": ohlcv_d["Prev_Low"],
                                        "Prev_Close": ohlcv_d["Prev_Close"],
                                        "Prev_Vol": ohlcv_d["Prev_Vol"],
                                        "Today_Vol": ohlcv_d["Today_Vol"],
                                        "Vol_vs_PrevDay": ohlcv_d["Vol_vs_PrevDay"],
                                        "1D_Vol_20D": f"{rel_vol}x",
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

            if auto_tg_send and (matches or bullish_15_to_5 or bearish_15_to_5):
                now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                tg_msg = [f"🕯️ F&O CANDLESTICK + VOLUME ALERT ({now_str} IST)\n"]
                if matches:
                    tg_msg.append(f"📌 1D Pattern + 5m Confirm ({len(matches)} स्टॉक्स):")
                    for m in matches[:15]:
                        tg_msg.append(
                            f"• {m['Signal']} {m['Stock']} | LTP: {m['LTP']} | {m['1D_Pattern']} | "
                            f"Vol vs Prev: {m['Vol_vs_PrevDay']} | Prev H/L: {m['Prev_High']}/{m['Prev_Low']}"
                        )
                if bullish_15_to_5:
                    tg_msg.append(f"\n🟢 15m->5m Bullish ({len(bullish_15_to_5)}): " + ", ".join([x["Stock"] for x in bullish_15_to_5[:15]]))
                if bearish_15_to_5:
                    tg_msg.append(f"\n🔴 15m->5m Bearish ({len(bearish_15_to_5)}): " + ", ".join([x["Stock"] for x in bearish_15_to_5[:15]]))

                if send_telegram_alert("\n".join(tg_msg), tg_bot_token, tg_chat_id):
                    st.toast("📲 F&O Candlestick अलर्ट Telegram वर पाठवला!")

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

# ==========================================
# TAB 3: NIFTY 500 SCREENER (PREV OHLCV + TODAY VOL)
# ==========================================
with tab_n500:
    st.subheader("🎯 Nifty 500 Exact Stock Screener")

    with st.expander("⚙️ Screener Parameters", expanded=True):
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            min_price = st.number_input("Min Price (₹)", min_value=1.0, value=50.0, step=10.0, key="n500_min_p")
            max_price = st.number_input("Max Price (₹)", min_value=10.0, value=50000.0, step=500.0, key="n500_max_p")
        with c2:
            min_vol_ratio = st.slider("Min Volume Spike (x 20D Avg)", 1.0, 5.0, 1.5, 0.1, key="n500_vol")
            min_prev_vol_ratio = st.slider("आजचा Vol / कालचा Vol (किमान पट)", 0.2, 5.0, 0.8, 0.1, key="n500_prev_vol")
        with c3:
            retest_tol_pct = st.slider("Retest Tolerance (%)", 0.5, 5.0, 1.5, 0.25, key="n500_ret")
            min_turnover_cr = st.number_input("Min Turnover (₹ Cr)", min_value=0.1, value=5.0, step=1.0, key="n500_turn")
        with c4:
            exclude_bearish = st.checkbox("Bearish News वगळा", value=True, key="n500_bear")

    n500_csv = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
    n500_list = load_stock_universe(n500_csv)
    st.caption(f"Loaded Nifty 500 Stocks: {len(n500_list)} ({n500_csv})")

    if st.button("🔍 Scan Nifty 500", type="primary", key="n500_scan_btn"):
        current_store = load_store()
        tok_ok, tok_msg = is_fyers_token_active(current_store)
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not tok_ok or not active_token or not active_cid:
            st.warning(f"⚠️ {tok_msg} कृपया आधी वर जाऊन Fyers लॉगिन करा आणि Access Token सेट करा.")
        elif not n500_list:
            st.warning("`nifty500_stocks.csv` किंवा `ind_nifty500list.csv` फाइल सापडली नाही. ती GitHub रिपॉझिटरीमध्ये `app.py` सोबत ठेवा.")
        else:
            fyers_client = get_fyers_client(active_cid, active_token)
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
                    df_sym = fetch_fyers_history_df(fyers_client, sym, resolution="D", days_back=240)
                    if df_sym is None or df_sym.empty:
                        continue
                    row = evaluate_nifty500_stock(
                        symbol=sym,
                        df=df_sym,
                        min_price=min_price,
                        max_price=max_price,
                        min_vol_ratio=min_vol_ratio,
                        min_prev_vol_ratio=min_prev_vol_ratio,
                        min_turnover=min_turnover_cr * 1_00_00_000,
                        retest_tolerance=retest_tol_pct / 100.0,
                    )
                    if row:
                        if exclude_bearish and "Bearish" in str(row.get("News Sentiment", "")):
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
                cols_order = [
                    "Stock", "Close", "6M_High", "Prev_Open", "Prev_High", "Prev_Low", "Prev_Close",
                    "Prev_Vol", "Today_Vol", "Vol_vs_PrevDay", "Vol_20D_Avg_x", "Turnover_Cr",
                    "News Sentiment", "Chart"
                ]
                df_res = df_res[[c for c in cols_order if c in df_res.columns]]
                st.success(f"अटी पूर्ण करणारे {len(df_res)} स्टॉक्स सापडले.")
                st.dataframe(
                    df_res,
                    column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                    use_container_width=True,
                    hide_index=True
                )

                if auto_tg_send:
                    now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                    tg_n500 = [f"🎯 NIFTY 500 SCREENER ALERT ({now_str} IST)\nएकूण {len(df_res)} स्टॉक्स:\n"]
                    for _, r in df_res.head(20).iterrows():
                        tg_n500.append(
                            f"• {r['Stock']} | Close: ₹{r['Close']} (6M High: ₹{r['6M_High']}) | "
                            f"Vol vs Prev: {r['Vol_vs_PrevDay']} | 20D Vol: {r['Vol_20D_Avg_x']}x | {r['News Sentiment']}"
                        )
                    if send_telegram_alert("\n".join(tg_n500), tg_bot_token, tg_chat_id):
                        st.toast("📲 Nifty 500 अलर्ट Telegram वर पाठवला!")
            else:
                st.info("सध्याच्या पॅरामीटर्सनुसार कोणताही स्टॉक जुळला नाही.")

# ==========================================
# TAB 4: DAILY EOD STRONG BULLISH / BEARISH TECHNICAL ANALYSIS & EXACT PARAMETERS
# ==========================================
with tab_eod_tech:
    st.subheader("📈 दररोज मार्केट बंद झाल्यानंतर (EOD) Strong Bullish / Bearish स्टॉक टेक्निकल अनालिसिस")
    st.markdown(
        "हा टॅब **दररोज मार्केट बंद झाल्यानंतर (3:30 PM IST नंतर)** स्ट्राँग Bullish किंवा Bearish मुव्हमेंट केलेल्या स्टॉक्सचे "
        "**संपूर्ण टेक्निकल पॅरामीटर्स (RSI 14, ADX 14, EMA 20/50, MACD, ATR%, Bollinger Bands, Volume Spike, Body%)** "
        "तपासतो, प्रत्येक दिवसाचा रेकॉर्ड सेव्ह करतो आणि पुढील स्क्रीनिंगसाठी **एक्झॅक्ट पॅरामीटर्स काय वापरावेत** याचा तक्ता देतो."
    )

    now_eod = datetime.now(IST)
    is_closed, close_status_msg = is_after_market_close_ist(now_eod)
    if is_closed:
        st.success(f"✅ {close_status_msg}")
    else:
        st.info(f"🕒 {close_status_msg}")

    c_eod1, c_eod2, c_eod3, c_eod4 = st.columns(4)
    with c_eod1:
        eod_universe_choice = st.selectbox(
            "स्टॉक युनिव्हर्स निवडा",
            ["F&O Stocks (fno_stocks.csv)", "Nifty 500 Stocks (nifty500_stocks.csv)"],
            key="eod_univ"
        )
    with c_eod2:
        eod_min_move = st.slider("किमान स्ट्राँग मुव्हमेंट (% ±)", 1.5, 10.0, 3.0, 0.5, key="eod_move_pct")
    with c_eod3:
        eod_min_vol = st.slider("किमान Volume Spike (x 20D Avg)", 0.8, 5.0, 1.2, 0.1, key="eod_vol_mult")
    with c_eod4:
        eod_auto_after_close = st.toggle(
            "⏰ 3:30 PM नंतर Auto-Update चालू ठेवा",
            value=False,
            key="eod_auto_toggle",
            help="हा टॅब उघडा ठेवल्यास मार्केट बंद होताच (3:30 PM IST नंतर) आजचा डेटा आपोआप अपडेट होईल."
        )

    def execute_eod_technical_analysis(univ_choice, min_move_pct, min_vol_x, send_tg=False):
        current_store = load_store()
        tok_ok, tok_msg = is_fyers_token_active(current_store)
        active_token = current_store.get("access_token", "").strip()
        active_cid = current_store.get("client_id", "").strip()

        if not tok_ok or not active_token or not active_cid:
            st.warning(f"⚠️ {tok_msg} कृपया वर जाऊन Fyers लॉगिन करा आणि आजचा Access Token जनरेट करा.")
            return

        if univ_choice.startswith("Nifty 500"):
            csv_file = "nifty500_stocks.csv" if os.path.exists("nifty500_stocks.csv") else "ind_nifty500list.csv"
            target_universe = load_stock_universe(csv_file)
        else:
            target_universe = load_stock_universe("fno_stocks.csv")

        fyers_eod = get_fyers_client(active_cid, active_token)
        eod_hits = []
        progress_eod = st.progress(0)
        status_eod = st.empty()
        total_u = len(target_universe)

        for idx, (fyers_sym, short_name, sector) in enumerate(target_universe, start=1):
            status_eod.text(f"EOD टेक्निकल तपासणी: {short_name} ({idx}/{total_u})")
            try:
                df_d = get_candles(fyers_eod, fyers_sym, "D", 220)
                if df_d is not None and not df_d.empty:
                    tech_row = compute_eod_technical_profile(fyers_sym, sector, df_d, min_move_pct=min_move_pct)
                    if tech_row and tech_row["Vol_20D_x"] >= min_vol_x:
                        eod_hits.append(tech_row)
            except Exception:
                pass

            if idx % 10 == 0:
                time.sleep(0.18)
            progress_eod.progress(idx / total_u)

        progress_eod.empty()
        status_eod.empty()

        if eod_hits:
            df_eod = pd.DataFrame(eod_hits).sort_values(by="Chg_%", ascending=False).reset_index(drop=True)
            trade_date = str(df_eod["Date"].iloc[0])

            # दररोजचा EOD इतिहास फाइलमध्ये सेव्ह करा
            hist_data = load_eod_tech_history()
            hist_data[trade_date] = {
                "updated_at_ist": datetime.now(IST).strftime("%Y-%m-%d %I:%M %p IST"),
                "universe": univ_choice,
                "min_move_pct": min_move_pct,
                "records": df_eod.to_dict(orient="records"),
            }
            save_eod_tech_history(hist_data)
            st.success(f"🎉 दिनांक **{trade_date}** साठी एकूण **{len(df_eod)}** स्ट्राँग मुव्हमेंट स्टॉक्सचे EOD टेक्निकल अनालिसिस अपडेट व सेव्ह झाले!")

            if send_tg:
                bull_top = df_eod[df_eod["Chg_%"] > 0].head(8)
                bear_top = df_eod[df_eod["Chg_%"] < 0].tail(8).iloc[::-1]
                tg_lines = [f"📈 EOD STRONG MOVERS & PARAMETERS ({trade_date})\n"]
                if not bull_top.empty:
                    tg_lines.append("🟢 Top Strong Bullish:")
                    for _, r in bull_top.iterrows():
                        tg_lines.append(
                            f"• {r['Stock']} ({r['Chg_%']:+.2f}%) | RSI:{r['RSI_14']} | ADX:{r['ADX_14']} | Vol:{r['Vol_20D_x']}x | {r['Exact_Parameters']}"
                        )
                if not bear_top.empty:
                    tg_lines.append("\n🔴 Top Strong Bearish:")
                    for _, r in bear_top.iterrows():
                        tg_lines.append(
                            f"• {r['Stock']} ({r['Chg_%']:+.2f}%) | RSI:{r['RSI_14']} | ADX:{r['ADX_14']} | Vol:{r['Vol_20D_x']}x | {r['Exact_Parameters']}"
                        )
                if send_telegram_alert("\n".join(tg_lines), tg_bot_token, tg_chat_id):
                    st.toast("📲 EOD Strong Movers अलर्ट Telegram वर पाठवला!")
        else:
            st.info("निवडलेल्या निकषानुसार कोणताही स्ट्राँग मुव्हमेंट स्टॉक आढळला नाही. किमान मुव्हमेंट % थोडा कमी करून तपासा.")

    if eod_auto_after_close:
        @st.fragment(run_every=600)
        def auto_eod_market_close_runner():
            now_chk = datetime.now(IST)
            closed_ok, _ = is_after_market_close_ist(now_chk)
            today_key = now_chk.strftime("%Y-%m-%d")
            hist_existing = load_eod_tech_history()
            if closed_ok and today_key not in hist_existing:
                st.info("⏰ मार्केट बंद झाले आहे (3:30 PM IST नंतर). आजचा EOD टेक्निकल डेटा आपोआप अपडेट करत आहे...")
                execute_eod_technical_analysis(eod_universe_choice, eod_min_move, eod_min_vol, send_tg=auto_tg_send)
            elif today_key in hist_existing:
                st.caption(f"✅ आजचा ({today_key}) EOD डेटा आधीच अपडेट झालेला आहे (वेळ: {hist_existing[today_key].get('updated_at_ist', '')}).")
            else:
                st.caption(f"⏳ 3:30 PM IST वाजता मार्केट बंद झाल्यानंतर ऑटो-अपडेट सुरू होईल (सध्याची वेळ: {now_chk.strftime('%I:%M %p IST')}).")

        auto_eod_market_close_runner()

    btn_col1, btn_col2 = st.columns([2, 1])
    with btn_col1:
        run_eod_now = st.button("📊 आत्ता EOD टेक्निकल अनालिसिस रन करा आणि अपडेट करा", type="primary", key="run_eod_btn")
    with btn_col2:
        if not is_closed:
            st.caption("टीप: 3:30 PM पूर्वी रन केल्यास Live इंट्रा-डे डेटावर तात्पुरते विश्लेषण दिसेल; 3:30 PM नंतर अंतिम EOD क्लोज डेटा सेव्ह होईल.")

    if run_eod_now:
        execute_eod_technical_analysis(eod_universe_choice, eod_min_move, eod_min_vol, send_tg=auto_tg_send)

    # सेव्ह केलेला दैनंदिन इतिहास आणि एक्झॅक्ट पॅरामीटर्स विश्लेषण दाखवा
    saved_eod_hist = load_eod_tech_history()
    if saved_eod_hist:
        available_dates = sorted(saved_eod_hist.keys(), reverse=True)
        st.divider()
        sel_date = st.selectbox("📅 दिनांक निवडा (Saved Daily EOD Reports):", available_dates, index=0, key="eod_date_select")
        day_entry = saved_eod_hist[sel_date]
        st.caption(f"शेवटचे अपडेट: **{day_entry.get('updated_at_ist', '-')}** | युनिव्हर्स: **{day_entry.get('universe', '-')}**")

        df_day = pd.DataFrame(day_entry.get("records", []))
        if not df_day.empty:
            st.subheader("🎯 निष्कर्ष: आजच्या Strong Moves साठी एक्झॅक्ट पॅरामीटर्स काय वापरावेत? (Parameter Benchmark)")
            df_bench = summarize_exact_winning_parameters(df_day)
            if not df_bench.empty:
                st.dataframe(df_bench, use_container_width=True, hide_index=True)

            # सर्व सेव्ह केलेल्या दिवसांचा एकत्रित पॅरामीटर ट्रेंड (Multi-Day Consistency)
            if len(available_dates) > 1:
                all_hist_rows = []
                for d_k in available_dates:
                    all_hist_rows.extend(saved_eod_hist[d_k].get("records", []))
                df_all_days = pd.DataFrame(all_hist_rows)
                if not df_all_days.empty:
                    with st.expander(f"📚 सर्व {len(available_dates)} दिवसांचा एकत्रित पॅरामीटर अभ्यास (Cumulative Exact Parameters)", expanded=False):
                        df_cum_bench = summarize_exact_winning_parameters(df_all_days)
                        st.dataframe(df_cum_bench, use_container_width=True, hide_index=True)

            st.divider()
            col_ebull, col_ebear = st.columns(2)
            df_bull_eod = df_day[df_day["Chg_%"] > 0].sort_values(by="Chg_%", ascending=False)
            df_bear_eod = df_day[df_day["Chg_%"] < 0].sort_values(by="Chg_%", ascending=True)

            with col_ebull:
                st.markdown(f"### 🟢 Strong Bullish स्टॉक्स ({len(df_bull_eod)})")
                if not df_bull_eod.empty:
                    st.dataframe(
                        df_bull_eod,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("या दिवशी Strong Bullish स्टॉक आढळला नाही.")

            with col_ebear:
                st.markdown(f"### 🔴 Strong Bearish स्टॉक्स ({len(df_bear_eod)})")
                if not df_bear_eod.empty:
                    st.dataframe(
                        df_bear_eod,
                        column_config={"Chart": st.column_config.LinkColumn("Chart", display_text="Open Chart")},
                        use_container_width=True,
                        hide_index=True
                    )
                else:
                    st.info("या दिवशी Strong Bearish स्टॉक आढळला नाही.")

            csv_bytes = df_day.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                label=f"⬇️ {sel_date} चा EOD Technical Report (CSV) डाउनलोड करा",
                data=csv_bytes,
                file_name=f"eod_strong_movers_{sel_date}.csv",
                mime="text/csv",
                key="dl_eod_csv"
            )
    else:
        st.info("अद्याप कोणताही EOD रेकॉर्ड सेव्ह केलेला नाही. मार्केट बंद झाल्यानंतर (3:30 PM IST नंतर) वरील बटणावर क्लिक करून आजचा पहिला डेटा जनरेट करा.")


# ==========================================
# TAB 4 (सगळ्यात शेवटी): DAILY NATIONAL, INTERNATIONAL & WEEKEND NEWS
# ==========================================
with tab_news:
    st.subheader("📰 डेली नॅशनल, इंटरनॅशनल आणि स्टॉक न्यूज अपडेट्स")

    news_sub1, news_sub2 = st.tabs([
        "🌐 डेली National व International मार्केट न्यूज",
        "📅 शनिवार-रविवार F&O स्टॉक न्यूज (सोमवारचा अंदाज)"
    ])

    with news_sub1:
        st.markdown("दररोजच्या **भारतीय (National)** आणि **जागतिक (International - US Fed, Crude, Geopolitics)** बातम्यांचे लाईव्ह अपडेट्स:")
        selected_cats = st.multiselect(
            "बातम्यांचे प्रकार निवडा:",
            [
                "National (India Market & Economy)",
                "International (Global Market, US Fed, Geopolitics)",
                "Sector & Corporate Breaking News"
            ],
            default=[
                "National (India Market & Economy)",
                "International (Global Market, US Fed, Geopolitics)",
                "Sector & Corporate Breaking News"
            ]
        )

        if st.button("🔄 डेली National & International बातम्या आणा", type="primary"):
            all_daily_news = []
            with st.spinner("ताज्या नॅशनल आणि इंटरनॅशनल बातम्या आणत आहे..."):
                for cat in selected_cats:
                    items = fetch_general_market_news(cat)
                    all_daily_news.extend(items)

            if all_daily_news:
                df_daily_news = pd.DataFrame(all_daily_news)
                st.success(f"एकूण {len(df_daily_news)} ताज्या बातम्या मिळाल्या!")
                st.dataframe(
                    df_daily_news,
                    column_config={
                        "English_News": st.column_config.LinkColumn("English बातमी", display_text="Read Full (EN)"),
                        "Marathi_News": st.column_config.LinkColumn("मराठी बातमी", display_text="मराठीत वाचा (MR)")
                    },
                    use_container_width=True,
                    hide_index=True
                )

                if auto_tg_send:
                    now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                    tg_news = [f"📰 DAILY NATIONAL & INTERNATIONAL NEWS ({now_str} IST)\n"]
                    for item in all_daily_news[:15]:
                        tg_news.append(
                            f"• [{item['Category']}] {item['Sentiment']} — {item['Headline']} ({item['Source']})"
                        )
                    if send_telegram_alert("\n".join(tg_news), tg_bot_token, tg_chat_id):
                        st.toast("📲 डेली मार्केट न्यूज अलर्ट Telegram वर पाठवला!")
            else:
                st.info("सध्या बातम्या लोड होऊ शकल्या नाहीत. कृपया थोड्या वेळाने पुन्हा प्रयत्न करा.")

    with news_sub2:
        st.markdown("या विभागात **शनिवार व रविवारच्या** ताज्या बातम्या तपासून सोमवारी कोणत्या F&O स्टॉकमध्ये **Bullish** किंवा **Bearish** हालचाल होऊ शकते याचा अंदाज दिला जातो.")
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

                if auto_tg_send:
                    now_str = datetime.now(IST).strftime("%d-%b %I:%M %p")
                    tg_wk = [f"📅 WEEKEND STOCK NEWS ALERT ({now_str} IST)\n"]
                    for w in weekend_hits[:15]:
                        tg_wk.append(f"• {w['Monday_Outlook']} | {w['Stock']}: {w['Top_Weekend_Headline']}")
                    if send_telegram_alert("\n".join(tg_wk), tg_bot_token, tg_chat_id):
                        st.toast("📲 वीकेंड स्टॉक न्यूज अलर्ट Telegram वर पाठवला!")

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
