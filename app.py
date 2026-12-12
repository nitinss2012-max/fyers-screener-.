import json
import os
import time
from datetime import datetime, timedelta, timezone
import pandas as pd
import streamlit as st
from fyers_apiv3 import fyersModel

st.set_page_config(page_title="Fyers 218 F&O Screener", layout="wide")
st.title("Fyers Breakout & Follow-up Screener (218 F&O)")

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"

FNO_FALLBACK = [
    ("360ONE", "Financial Services"), ("ABB", "Capital Goods"), ("ABCAPITAL", "Financial Services"),
    ("ADANIENSOL", "Power"), ("ADANIENT", "Metals & Mining"), ("ADANIGREEN", "Power"),
    ("ADANIPORTS", "Services"), ("ADANIPOWER", "Power"), ("ALKEM", "Healthcare"),
    ("AMBER", "Consumer Durables"), ("AMBUJACEM", "Construction Materials"), ("ANGELONE", "Financial Services"),
    ("APLAPOLLO", "Capital Goods"), ("APOLLOHOSP", "Healthcare"), ("ASHOKLEY", "Automobile"),
    ("ASIANPAINT", "Consumer Durables"), ("ASTRAL", "Capital Goods"), ("AUBANK", "Financial Services"),
    ("AUROPHARMA", "Healthcare"), ("AXISBANK", "Financial Services"), ("BAJAJ-AUTO", "Automobile"),
    ("BAJAJFINSV", "Financial Services"), ("BAJAJHLDNG", "Financial Services"), ("BAJFINANCE", "Financial Services"),
    ("BANDHANBNK", "Financial Services"), ("BANKBARODA", "Financial Services"), ("BANKINDIA", "Financial Services"),
    ("BDL", "Capital Goods"), ("BEL", "Capital Goods"), ("BHARATFORG", "Automobile"),
    ("BHARTIARTL", "Telecom"), ("BHEL", "Capital Goods"), ("BIOCON", "Healthcare"),
    ("BLUESTARCO", "Consumer Durables"), ("BOSCHLTD", "Automobile"), ("BPCL", "Oil & Gas"),
    ("BRITANNIA", "FMCG"), ("BSE", "Financial Services"), ("CAMS", "Financial Services"),
    ("CANBK", "Financial Services"), ("CDSL", "Financial Services"), ("CGPOWER", "Capital Goods"),
    ("CHOLAFIN", "Financial Services"), ("CIPLA", "Healthcare"), ("COALINDIA", "Oil & Gas"),
    ("COCHINSHIP", "Capital Goods"), ("COFORGE", "IT"), ("COLPAL", "FMCG"),
    ("CONCOR", "Services"), ("COROMANDEL", "Chemicals"), ("CROMPTON", "Consumer Durables"),
    ("CUB", "Financial Services"), ("CUMMINSIND", "Capital Goods"), ("CYIENT", "IT"),
    ("DABUR", "FMCG"), ("DALBHARAT", "Construction Materials"), ("DELHIVERY", "Services"),
    ("DIVISLAB", "Healthcare"), ("DIXON", "Consumer Durables"), ("DLF", "Realty"),
    ("DMART", "Consumer Services"), ("DRREDDY", "Healthcare"), ("EICHERMOT", "Automobile"),
    ("ETERNAL", "Consumer Services"), ("EXIDEIND", "Automobile"), ("FEDERALBNK", "Financial Services"),
    ("FORTIS", "Healthcare"), ("GAIL", "Oil & Gas"), ("GLENMARK", "Healthcare"),
    ("GMRAIRPORT", "Services"), ("GODREJCP", "FMCG"), ("GODREJPROP", "Realty"),
    ("GRANULES", "Healthcare"), ("GRASIM", "Construction Materials"), ("HAL", "Capital Goods"),
    ("HAVELLS", "Consumer Durables"), ("HCLTECH", "IT"), ("HDFCAMC", "Financial Services"),
    ("HDFCBANK", "Financial Services"), ("HDFCLIFE", "Financial Services"), ("HEROMOTOCO", "Automobile"),
    ("HFCL", "Telecom"), ("HINDALCO", "Metals & Mining"), ("HINDCOPPER", "Metals & Mining"),
    ("HINDPETRO", "Oil & Gas"), ("HINDUNILVR", "FMCG"), ("HINDZINC", "Metals & Mining"),
    ("HUDCO", "Financial Services"), ("ICICIBANK", "Financial Services"), ("ICICIGI", "Financial Services"),
    ("ICICIPRULI", "Financial Services"), ("IDEA", "Telecom"), ("IDFCFIRSTB", "Financial Services"),
    ("IEX", "Financial Services"), ("IGL", "Oil & Gas"), ("IIFL", "Financial Services"),
    ("INDHOTEL", "Consumer Services"), ("INDIANB", "Financial Services"), ("INDIGO", "Services"),
    ("INDUSINDBK", "Financial Services"), ("INDUSTOWER", "Telecom"), ("INFY", "IT"),
    ("IOC", "Oil & Gas"), ("IRB", "Construction"), ("IRCTC", "Consumer Services"),
    ("IRFC", "Financial Services"), ("ITC", "FMCG"), ("JINDALSTEL", "Metals & Mining"),
    ("JIOFIN", "Financial Services"), ("JSWENERGY", "Power"), ("JSWSTEEL", "Metals & Mining"),
    ("JUBLFOOD", "Consumer Services"), ("KALYANKJIL", "Consumer Durables"), ("KAYNES", "Capital Goods"),
    ("KEI", "Capital Goods"), ("KFINTECH", "Financial Services"), ("KOTAKBANK", "Financial Services"),
    ("KPITTECH", "IT"), ("LAURUSLABS", "Healthcare"), ("LICHSGFIN", "Financial Services"),
    ("LICI", "Financial Services"), ("LODHA", "Realty"), ("LT", "Construction"),
    ("LTF", "Financial Services"), ("LTIM", "IT"), ("LTTS", "IT"),
    ("LUPIN", "Healthcare"), ("M&M", "Automobile"), ("M&MFIN", "Financial Services"),
    ("MANAPPURAM", "Financial Services"), ("MANKIND", "Healthcare"), ("MARICO", "FMCG"),
    ("MARUTI", "Automobile"), ("MAXHEALTH", "Healthcare"), ("MAZDOCK", "Capital Goods"),
    ("MCX", "Financial Services"), ("MFSL", "Financial Services"), ("MGL", "Oil & Gas"),
    ("MOTHERSON", "Automobile"), ("MPHASIS", "IT"), ("MRF", "Automobile"),
    ("MUTHOOTFIN", "Financial Services"), ("NATIONALUM", "Metals & Mining"), ("NAUKRI", "Consumer Services"),
    ("NBCC", "Construction"), ("NCC", "Construction"), ("NESTLEIND", "FMCG"),
    ("NHPC", "Power"), ("NMDC", "Metals & Mining"), ("NTPC", "Power"),
    ("NUVAMA", "Financial Services"), ("NYKAA", "Consumer Services"), ("OBEROIRLTY", "Realty"),
    ("OFSS", "IT"), ("OIL", "Oil & Gas"), ("ONGC", "Oil & Gas"),
    ("PAGEIND", "Textiles"), ("PATANJALI", "FMCG"), ("PAYTM", "Financial Services"),
    ("PERSISTENT", "IT"), ("PETRONET", "Oil & Gas"), ("PFC", "Financial Services"),
    ("PGEL", "Consumer Durables"), ("PHOENIXLTD", "Realty"), ("PIDILITIND", "Chemicals"),
    ("PIIND", "Chemicals"), ("PNB", "Financial Services"), ("PNBHOUSING", "Financial Services"),
    ("POLICYBZR", "Financial Services"), ("POLYCAB", "Capital Goods"), ("POONAWALLA", "Financial Services"),
    ("POWERGRID", "Power"), ("POWERINDIA", "Capital Goods"), ("PPLPHARMA", "Healthcare"),
    ("PRESTIGE", "Realty"), ("RBLBANK", "Financial Services"), ("RECLTD", "Financial Services"),
    ("RELIANCE", "Oil & Gas"), ("RVNL", "Construction"), ("SAIL", "Metals & Mining"),
    ("SAMMAANCAP", "Financial Services"), ("SBICARD", "Financial Services"), ("SBILIFE", "Financial Services"),
    ("SBIN", "Financial Services"), ("SHREECEM", "Construction Materials"), ("SHRIRAMFIN", "Financial Services"),
    ("SIEMENS", "Capital Goods"), ("SJVN", "Power"), ("SOLARINDS", "Chemicals"),
    ("SONACOMS", "Automobile"), ("SRF", "Chemicals"), ("SUNPHARMA", "Healthcare"),
    ("SUPREMEIND", "Capital Goods"), ("SUZLON", "Capital Goods"), ("SYNGENE", "Healthcare"),
    ("TATACHEM", "Chemicals"), ("TATACOMM", "Telecom"), ("TATACONSUM", "FMCG"),
    ("TATAELXSI", "IT"), ("TATAMOTORS", "Automobile"), ("TATAPOWER", "Power"),
    ("TATASTEEL", "Metals & Mining"), ("TATATECH", "IT"), ("TCS", "IT"),
    ("TECHM", "IT"), ("TIINDIA", "Automobile"), ("TITAGARH", "Capital Goods"),
    ("TITAN", "Consumer Durables"), ("TORNTPHARM", "Healthcare"), ("TORNTPOWER", "Power"),
    ("TRENT", "Consumer Services"), ("TVSMOTOR", "Automobile"), ("ULTRACEMCO", "Construction Materials"),
    ("UNIONBANK", "Financial Services"), ("UNITDSPR", "FMCG"), ("UNOMINDA", "Automobile"),
    ("UPL", "Chemicals"), ("VBL", "FMCG"), ("VEDL", "Metals & Mining"),
    ("VOLTAS", "Consumer Durables"), ("WIPRO", "IT"), ("YESBANK", "Financial Services"),
    ("ZYDUSLIFE", "Healthcare")
]

def load_saved_token():
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("client_id", "JBLOG8RY8P-100"), data.get("access_token", "")
        except Exception:
            pass
    return "JBLOG8RY8P-100", ""

def save_token_to_file(cid, tok):
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"client_id": cid.strip(), "access_token": tok.strip(), "updated_at": datetime.now(IST).isoformat()}, f)

saved_cid, saved_token = load_saved_token()

with st.expander("🔑 Token Settings (एकदा सेव्ह केल्यावर पुन्हा टाकावे लागणार नाही)", expanded=not bool(saved_token)):
    client_id = st.text_input("Fyers App ID (Client ID)", value=saved_cid, type="password")
    access_token = st.text_input("Access Token", value=saved_token, type="password")
    if st.button("💾 Token सेव्ह करा"):
        save_token_to_file(client_id, access_token)
        st.success("Token सेव्ह झाला! पुढच्या वेळी आपोआप लोड होईल.")

def load_stock_universe(csv_path="fno_stocks.csv"):
    rows = []
    if os.path.exists(csv_path):
        df_list = pd.read_csv(csv_path)
        for _, row in df_list.iterrows():
            rows.append((str(row["symbol"]).strip(), str(row.get("sector", "F&O")).strip()))
    else:
        rows = FNO_FALLBACK

    universe = []
    for raw_sym, sector in rows:
        fyers_sym = raw_sym if raw_sym.startswith("NSE:") else f"NSE:{raw_sym}-EQ"
        short_name = fyers_sym.replace("NSE:", "").replace("-EQ", "")
        universe.append((fyers_sym, short_name, sector if sector else "F&O"))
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

def check_daily_setup(df_daily):
    if len(df_daily) < 25:
        return False, 0.0
    recent_15 = df_daily.iloc[-16:-1]
    high_15 = recent_15["high"].max()
    low_15 = recent_15["low"].min()
    if low_15 <= 0:
        return False, 0.0
    range_pct = ((high_15 - low_15) / low_15) * 100
    avg_vol_20 = df_daily["volume"].iloc[-21:-1].mean()
    latest_vol = df_daily["volume"].iloc[-1]
    latest_close = df_daily["close"].iloc[-1]

    is_tight_range = range_pct < 8.0
    is_breakout = latest_close > high_15
    is_vol_spike = avg_vol_20 > 0 and latest_vol > (avg_vol_20 * 1.8)
    rel_vol = round(latest_vol / avg_vol_20, 2) if avg_vol_20 > 0 else 0.0
    return (is_tight_range and is_breakout and is_vol_spike), rel_vol

def check_5min_followup(df_5m):
    if len(df_5m) < 15:
        return False, None
    prev_resistance = df_5m["high"].iloc[-12:-2].max()
    avg_5m_vol = df_5m["volume"].iloc[-12:-2].mean()
    breakout_candle = df_5m.iloc[-2]
    followup_candle = df_5m.iloc[-1]

    cond_bo = (
        breakout_candle["close"] > prev_resistance
        and breakout_candle["close"] > breakout_candle["open"]
        and (avg_5m_vol == 0 or breakout_candle["volume"] > avg_5m_vol * 1.5)
    )
    cond_fu = (
        followup_candle["close"] >= breakout_candle["close"]
        and (avg_5m_vol == 0 or followup_candle["volume"] > avg_5m_vol * 1.1)
    )
    if cond_bo and cond_fu:
        return True, followup_candle["datetime"].strftime("%d-%m %H:%M")
    return False, None

stock_list = load_stock_universe("fno_stocks.csv")
st.caption(f"एकूण स्कॅन होणारे स्टॉक्स: {len(stock_list)}")

if st.button("🚀 स्कॅन सुरू करा (Run Screener)"):
    if not access_token.strip():
        st.warning("कृपया वर Access Token टाकून 'Token सेव्ह करा' दाबा.")
    else:
        save_token_to_file(client_id, access_token)
        fyers = fyersModel.FyersModel(client_id=client_id.strip(), is_async=False, token=access_token.strip(), log_path="")
        matches = []
        progress = st.progress(0)
        status_text = st.empty()

        for idx, (fyers_symbol, short_name, sector) in enumerate(stock_list):
            status_text.text(f"स्कॅनिंग: {short_name} ({idx + 1}/{len(stock_list)})")
            try:
                df_d = get_candles(fyers, fyers_symbol, "D", 60)
                df_5m = get_candles(fyers, fyers_symbol, "5", 7)
                if not df_d.empty and not df_5m.empty:
                    daily_ok, rel_vol = check_daily_setup(df_d)
                    intraday_ok, trig_time = check_5min_followup(df_5m)
                    if daily_ok and intraday_ok:
                        matches.append({
                            "Stock": short_name,
                            "Sector": sector,
                            "Time": trig_time,
                            "LTP": round(df_5m["close"].iloc[-1], 2),
                            "1D_Vol": f"{rel_vol}x"
                        })
                time.sleep(0.15)
            except Exception:
                pass
            progress.progress((idx + 1) / len(stock_list))

        status_text.text("स्कॅनिंग पूर्ण झाले.")
        if matches:
            st.success(f"एकूण {len(matches)} स्टॉक्स सापडले!")
            st.dataframe(pd.DataFrame(matches), use_container_width=True)
        else:
            st.info("सध्या सर्व अटी पूर्ण करणारा कोणताही स्टॉक सापडला नाही.")
