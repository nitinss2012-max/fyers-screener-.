import streamlit as st
import pandas as pd
import numpy as np
from datetime import datetime, time
import pytz

# ==============================================================================
# BHARAT MARKET - MAIN STREAMLIT APPLICATION (app.py)
# ==============================================================================
# हे मॉड्यूल तुमच्या जुन्या app.py ला थेट replace करण्यासाठी तयार केले आहे.
# यामध्ये:
# 1. CSV फाईल्समधून (F&O / Nifty 500, Daily 1D, Intraday 5m/15m, आणि Saved EOD CSV)
#    डेटा सुरक्षितपणे लोड करण्याची सोय आहे.
# 2. तुमचा आधीचा EOD टेक्निकल अ‍ॅनालिसिस (2026-12-14 च्या CSV मध्ये वापरलेले कॉलम्स व चार्ट लिंकसह)
#    आणि सुधारित कमी/व्यावहारिक थ्रेशोल्ड्स आहेत.
# 3. `pro_intraday_screener.py` मधील `render_pro_intraday_screener_tab()` थेट जोडलेला आहे.
# ==============================================================================

st.set_page_config(
    page_title="Bharat Market — Pro Intraday & EOD Screener",
    page_icon="📈",
    layout="wide",
)

IST = pytz.timezone("Asia/Kolkata")

try:
    from pro_intraday_screener import render_pro_intraday_screener_tab, calculate_ema, calculate_rsi
    PRO_SCREENER_AVAILABLE = True
except ImportError:
    PRO_SCREENER_AVAILABLE = False

    def calculate_ema(series: pd.Series, period: int) -> pd.Series:
        return series.ewm(span=period, adjust=False).mean()

    def calculate_rsi(series: pd.Series, period: int = 14) -> pd.Series:
        delta = series.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))


def now_ist() -> datetime:
    return datetime.now(IST)


def is_market_open() -> bool:
    current = now_ist()
    if current.weekday() >= 5:
        return False
    return time(9, 15) <= current.time() <= time(15, 30)


@st.cache_data(ttl=300)
def load_stock_universe(universe_choice: str) -> list[dict]:
    """
    fno_stocks.csv किंवा nifty500.csv मधून स्टॉक युनिव्हर्स वाचतो.
    CSV सापडल्यास त्यातील symbol/stock आणि sector कॉलम्स वापरतो; नसल्यास डिफॉल्ट लिस्ट देतो.
    """
    file_map = {
        "F&O Stocks (fno_stocks.csv)": ["fno_stocks.csv", "data/fno_stocks.csv"],
        "Nifty 500 (nifty500.csv)": ["nifty500.csv", "data/nifty500.csv"],
    }
    for path in file_map.get(universe_choice, []):
        try:
            df = pd.read_csv(path)
            cols_lower = {c.lower(): c for c in df.columns}
            sym_col = cols_lower.get("symbol") or cols_lower.get("stock") or cols_lower.get("ticker")
            sec_col = cols_lower.get("sector") or cols_lower.get("industry")
            if sym_col:
                records = []
                for _, row in df.iterrows():
                    sym = str(row[sym_col]).strip().replace("NSE:", "").replace("-EQ", "")
                    sec = str(row[sec_col]).strip() if sec_col and pd.notna(row[sec_col]) else "General"
                    if sym:
                        records.append({"symbol": sym, "sector": sec})
                if records:
                    return records
        except Exception:
            continue

    return [
        {"symbol": "HEROMOTOCO", "sector": "Automobile"},
        {"symbol": "GMRAIRPORT", "sector": "Services"},
        {"symbol": "TATACOMM", "sector": "Telecom"},
        {"symbol": "RELIANCE", "sector": "Energy"},
        {"symbol": "HDFCBANK", "sector": "Banking"},
        {"symbol": "ICICIBANK", "sector": "Banking"},
        {"symbol": "INFY", "sector": "IT"},
        {"symbol": "TCS", "sector": "IT"},
        {"symbol": "LT", "sector": "Infrastructure"},
        {"symbol": "SBIN", "sector": "Banking"},
    ]


@st.cache_data(ttl=300)
def fetch_daily_data(symbol: str) -> pd.DataFrame | None:
    """
    प्रत्येक स्टॉकचा Daily (1D) डेटा CSV मधून (उदा. data/daily/{symbol}.csv किंवा daily_data.csv) लोड करतो.
    तुमच्याकडे Fyers API फंक्शन असल्यास येथे थेट जोडता येते.
    """
    candidates = [
        f"data/daily/{symbol}.csv",
        f"daily/{symbol}.csv",
        f"{symbol}_1D.csv",
    ]
    for path in candidates:
        try:
            df = pd.read_csv(path)
            cols_lower = {c.lower(): c for c in df.columns}
            rename_map = {}
            for target, aliases in {
                "Date": ["date", "datetime", "timestamp", "time"],
                "Open": ["open", "o"],
                "High": ["high", "h"],
                "Low": ["low", "l"],
                "Close": ["close", "c", "ltp"],
                "Volume": ["volume", "vol", "v"],
            }.items():
                for a in aliases:
                    if a in cols_lower:
                        rename_map[cols_lower[a]] = target
                        break
            df = df.rename(columns=rename_map)
            required = {"Date", "High", "Low", "Close", "Volume"}
            if required.issubset(df.columns):
                df["Date"] = pd.to_datetime(df["Date"])
                for num_col in ["Open", "High", "Low", "Close", "Volume"]:
                    if num_col in df.columns:
                        df[num_col] = pd.to_numeric(df[num_col], errors="coerce")
                return df.dropna(subset=["Date", "High", "Low", "Close", "Volume"]).sort_values("Date")
        except Exception:
            continue
    return None


@st.cache_data(ttl=120)
def fetch_intraday_data(symbol: str) -> pd.DataFrame | None:
    """
    प्रत्येक स्टॉकचा Intraday (5m/15m) डेटा CSV मधून (उदा. data/intraday/{symbol}.csv किंवा intraday_5m.csv) लोड करतो.
    """
    candidates = [
        f"data/intraday/{symbol}.csv",
        f"intraday/{symbol}.csv",
        f"{symbol}_5m.csv",
    ]
    for path in candidates:
        try:
            df = pd.read_csv(path)
            cols_lower = {c.lower(): c for c in df.columns}
            rename_map = {}
            for target, aliases in {
                "Datetime": ["datetime", "date", "timestamp", "time"],
                "Open": ["open", "o"],
                "High": ["high", "h"],
                "Low": ["low", "l"],
                "Close": ["close", "c", "ltp"],
                "Volume": ["volume", "vol", "v"],
            }.items():
                for a in aliases:
                    if a in cols_lower:
                        rename_map[cols_lower[a]] = target
                        break
            df = df.rename(columns=rename_map)
            required = {"Datetime", "High", "Low", "Close", "Volume"}
            if required.issubset(df.columns):
                df["Datetime"] = pd.to_datetime(df["Datetime"])
                for num_col in ["Open", "High", "Low", "Close", "Volume"]:
                    if num_col in df.columns:
                        df[num_col] = pd.to_numeric(df[num_col], errors="coerce")
                df = df.dropna(subset=["Datetime", "High", "Low", "Close", "Volume"]).sort_values("Datetime")
                if not df.empty:
                    last_day = df["Datetime"].dt.date.max()
                    return df[df["Datetime"].dt.date == last_day].reset_index(drop=True)
        except Exception:
            continue
    return None


def run_eod_analysis(stock_universe: list[dict], min_move_pct: float, min_vol_20d: float, report_date: str) -> pd.DataFrame:
    """
    Daily (1D) CSV डेटा उपलब्ध असल्यास EOD Bullish/Bearish मूव्हर्स मोजतो.
    """
    rows = []
    for item in stock_universe:
        sym = item["symbol"]
        sec = item["sector"]
        d_df = fetch_daily_data(sym)
        if d_df is None or len(d_df) < 22:
            continue

        d_df = d_df.sort_values("Date").reset_index(drop=True)
        d_df["EMA_20"] = calculate_ema(d_df["Close"], 20)
        d_df["EMA_50"] = calculate_ema(d_df["Close"], 50)
        d_df["RSI_14"] = calculate_rsi(d_df["Close"], 14)

        latest = d_df.iloc[-1]
        prev = d_df.iloc[-2]
        vol_20d_avg = float(d_df["Volume"].iloc[-21:-1].mean())
        prev_vol = float(prev["Volume"])

        close_val = float(latest["Close"])
        prev_close = float(prev["Close"])
        chg_pct = ((close_val - prev_close) / prev_close) * 100.0 if prev_close else 0.0
        vol_20d_x = float(latest["Volume"]) / vol_20d_avg if vol_20d_avg > 0 else 0.0
        vol_prev_x = float(latest["Volume"]) / prev_vol if prev_vol > 0 else 0.0

        if abs(chg_pct) >= min_move_pct and vol_20d_x >= min_vol_20d:
            direction = "🟢 Strong Bullish" if chg_pct > 0 else "🔴 Strong Bearish"
            ema_20 = float(latest["EMA_20"])
            ema_50 = float(latest["EMA_50"])
            rsi_14 = float(latest["RSI_14"]) if not np.isnan(latest["RSI_14"]) else 50.0
            dist_ema20 = ((close_val - ema_20) / ema_20) * 100.0 if ema_20 else 0.0

            rows.append({
                "Date": report_date,
                "Direction": direction,
                "Stock": sym,
                "Sector": sec,
                "Close": round(close_val, 2),
                "Chg_%": round(chg_pct, 2),
                "Vol_20D_x": round(vol_20d_x, 2),
                "Vol_vs_Prev_x": round(vol_prev_x, 2),
                "RSI_14": round(rsi_14, 1),
                "EMA_20": round(ema_20, 2),
                "EMA_50": round(ema_50, 2),
                "Dist_EMA20_%": round(dist_ema20, 2),
                "EMA_Trend": "Above EMA20" if close_val > ema_20 else "Below EMA20",
                "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{sym}",
            })
    return pd.DataFrame(rows)


def main():
    current_dt = now_ist()
    st.title("📈 Bharat Market — Pro Intraday & EOD Screener")

    if is_market_open():
        st.success(f"🟢 मार्केट चालू आहे ({current_dt.strftime('%I:%M:%S %p IST')}) — लाइव्ह इंट्राडे स्कॅनिंग उपलब्ध.")
    else:
        st.info(f"✅ मार्केट बंद झाले आहे ({current_dt.strftime('%I:%M:%S %p IST')}) — अंतिम EOD / सेव्ह केलेला डेटा उपलब्ध आहे.")

    with st.sidebar:
        st.header("⚙️ ग्लोबल सेटिंग्ज")
        universe_choice = st.selectbox(
            "स्टॉक युनिव्हर्स निवडा",
            options=["F&O Stocks (fno_stocks.csv)", "Nifty 500 (nifty500.csv)"],
            index=0,
        )
        index_trend = st.selectbox(
            "इंडेक्स ट्रेंड (Nifty / Banknifty / Sensex)",
            options=["Neutral", "Bullish", "Bearish"],
            index=0,
        )
        st.markdown("**सेक्टर ट्रेंड (ऐच्छिक):**")
        sec_bull_input = st.text_input("Bullish सेक्टर्स (स्वल्पविरामाने)", placeholder="उदा. IT, Telecom, Pharma")
        sec_bear_input = st.text_input("Bearish सेक्टर्स (स्वल्पविरामाने)", placeholder="उदा. Automobile, Services")

    sector_trend_map = {}
    for s in [x.strip() for x in sec_bull_input.split(",") if x.strip()]:
        sector_trend_map[s] = "Bullish"
    for s in [x.strip() for x in sec_bear_input.split(",") if x.strip()]:
        sector_trend_map[s] = "Bearish"

    stock_universe = load_stock_universe(universe_choice)

    tab1, tab2 = st.tabs([
        "🎯 Pro Intraday Screener (5m/15m + 1D)",
        "📊 Daily EOD Movers (1D CSV)",
    ])

    with tab1:
        if PRO_SCREENER_AVAILABLE:
            render_pro_intraday_screener_tab(
                stock_universe=stock_universe,
                fetch_daily_fn=fetch_daily_data,
                fetch_intraday_fn=fetch_intraday_data,
                index_trend=index_trend,
                sector_trend_map=sector_trend_map,
            )
        else:
            st.error("`pro_intraday_screener.py` ही फाईल `app.py` च्या त्याच फोल्डरमध्ये असणे आवश्यक आहे.")

    with tab2:
        st.subheader("📊 Daily EOD Bullish / Bearish Movers")
        col1, col2, col3 = st.columns(3)
        with col1:
            min_move_pct = st.slider("किमान स्ट्रॉंग मुव्हमेंट (% ±)", min_value=1.0, max_value=10.0, value=2.5, step=0.25)
        with col2:
            min_vol_20d = st.slider("किमान Volume Spike (x 20D Avg)", min_value=1.0, max_value=5.0, value=1.2, step=0.1)
        with col3:
            report_date = st.text_input("रिपोर्ट दिनांक", value=current_dt.strftime("%Y-%m-%d"))

        if st.button("📈 EOD स्कॅन रन करा", use_container_width=True):
            eod_df = run_eod_analysis(stock_universe, min_move_pct, min_vol_20d, report_date)
            if eod_df.empty:
                st.warning("स्थानिक 1D CSV डेटा सापडला नाही किंवा दिलेल्या निकषांत स्टॉक्स नाहीत. तुम्ही सेव्ह केलेली CSV फाईल खाली अपलोड करू शकता.")
            else:
                st.dataframe(eod_df, use_container_width=True, hide_index=True)

        uploaded_csv = st.file_uploader("किंवा आधी एक्सपोर्ट केलेली EOD CSV फाईल तपासा", type=["csv"])
        if uploaded_csv is not None:
            up_df = pd.read_csv(uploaded_csv)
            st.dataframe(up_df, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
