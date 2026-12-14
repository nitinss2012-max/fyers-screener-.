import streamlit as st
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, time
import pytz

# ==============================================================================
# BHARAT MARKET - MAIN STREAMLIT APPLICATION (app.py)
# ==============================================================================
# 1. Streamlit Secrets मध्ये जे आहे तेच थेट fetch केले जाते (नवीन auth/login flow नाही).
# 2. session_state / @st.cache_resource वापरून Fyers client व token एकदाच तयार
#    केले जातात आणि पुन्हा पुन्हा generate केले जात नाहीत.
# 3. `nifty500_stocks.csv` आणि `fno_stocks.csv` सपोर्ट केले आहेत.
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

try:
    from fyers_apiv3 import fyersModel
    FYERS_SDK_AVAILABLE = True
except ImportError:
    FYERS_SDK_AVAILABLE = False


def now_ist() -> datetime:
    return datetime.now(IST)


def is_market_open() -> bool:
    current = now_ist()
    if current.weekday() >= 5:
        return False
    return time(9, 15) <= current.time() <= time(15, 30)


def _read_secrets_credentials() -> tuple[str | None, str | None]:
    """
    Streamlit Secrets मध्ये जे आहे तेच थेट fetch करते.
    """
    client_id = None
    access_token = None

    try:
        if "fyers" in st.secrets:
            sec = st.secrets["fyers"]
            client_id = sec.get("client_id") or sec.get("app_id")
            access_token = sec.get("access_token") or sec.get("token")
        if not client_id:
            client_id = (
                st.secrets.get("FYERS_CLIENT_ID")
                or st.secrets.get("FYERS_APP_ID")
                or st.secrets.get("client_id")
                or st.secrets.get("app_id")
            )
        if not access_token:
            access_token = (
                st.secrets.get("FYERS_ACCESS_TOKEN")
                or st.secrets.get("FYERS_TOKEN")
                or st.secrets.get("access_token")
                or st.secrets.get("token")
            )
    except Exception:
        return None, None

    c_str = str(client_id).strip() if client_id else None
    t_str = str(access_token).strip() if access_token else None
    return c_str, t_str


@st.cache_resource(show_spinner=False)
def _build_fyers_client(client_id: str, access_token: str):
    if not FYERS_SDK_AVAILABLE or not client_id or not access_token:
        return None
    try:
        return fyersModel.FyersModel(
            client_id=client_id,
            token=access_token,
            is_async=False,
            log_path="",
        )
    except Exception:
        return None


def get_fyers_client():
    """
    Secrets मधील credentials वापरून Fyers client एकदाच तयार करतो व session_state मध्ये ठेवतो.
    """
    if "fyers_client" in st.session_state and st.session_state["fyers_client"] is not None:
        return st.session_state["fyers_client"]

    client_id, access_token = _read_secrets_credentials()
    if not client_id or not access_token:
        st.session_state["fyers_client"] = None
        return None

    client = _build_fyers_client(client_id, access_token)
    st.session_state["fyers_client"] = client
    return client


def format_fyers_symbol(symbol: str) -> str:
    clean = str(symbol).strip().upper()
    if clean.startswith("NSE:") and clean.endswith("-EQ"):
        return clean
    clean = clean.replace("NSE:", "").replace("-EQ", "").strip()
    return f"NSE:{clean}-EQ"


def fetch_fyers_candles(symbol: str, resolution: str, days_back: int) -> pd.DataFrame | None:
    """
    एकदा तयार झालेल्या Fyers client वरून historical candles आणतो.
    """
    fyers = get_fyers_client()
    if fyers is None:
        return None

    end_dt = now_ist()
    start_dt = end_dt - timedelta(days=days_back)

    payload = {
        "symbol": format_fyers_symbol(symbol),
        "resolution": str(resolution),
        "date_format": "1",
        "range_from": start_dt.strftime("%Y-%m-%d"),
        "range_to": end_dt.strftime("%Y-%m-%d"),
        "cont_flag": "1",
    }

    try:
        resp = fyers.history(data=payload)
        if not isinstance(resp, dict) or resp.get("s") != "ok":
            return None
        candles = resp.get("candles") or []
        if not candles:
            return None

        df = pd.DataFrame(candles, columns=["Epoch", "Open", "High", "Low", "Close", "Volume"])
        dt_series = pd.to_datetime(df["Epoch"], unit="s", utc=True).dt.tz_convert(IST).dt.tz_localize(None)
        if str(resolution).upper() == "D":
            df["Date"] = dt_series.dt.normalize()
        else:
            df["Datetime"] = dt_series
        for col in ["Open", "High", "Low", "Close", "Volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        return df.dropna().reset_index(drop=True)
    except Exception:
        return None


@st.cache_data(ttl=300)
def load_stock_universe(universe_choice: str) -> list[dict]:
    """
    fno_stocks.csv किंवा nifty500_stocks.csv मधून स्टॉक युनिव्हर्स वाचतो.
    """
    file_map = {
        "F&O Stocks (fno_stocks.csv)": ["fno_stocks.csv", "data/fno_stocks.csv"],
        "Nifty 500 (nifty500_stocks.csv)": ["nifty500_stocks.csv", "nifty500.csv", "data/nifty500_stocks.csv", "data/nifty500.csv"],
    }
    for path in file_map.get(universe_choice, []):
        try:
            df = pd.read_csv(path)
            cols_lower = {c.lower().strip(): c for c in df.columns}
            sym_col = (
                cols_lower.get("symbol")
                or cols_lower.get("stock")
                or cols_lower.get("ticker")
                or cols_lower.get("fyers_symbol")
            )
            sec_col = cols_lower.get("sector") or cols_lower.get("industry")
            if sym_col:
                records = []
                for _, row in df.iterrows():
                    sym = str(row[sym_col]).strip().replace("NSE:", "").replace("-EQ", "")
                    sec = str(row[sec_col]).strip() if sec_col and pd.notna(row[sec_col]) else "General"
                    if sym and sym.lower() != "nan":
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


def _load_local_csv(candidates: list[str], dt_target_col: str) -> pd.DataFrame | None:
    for path in candidates:
        try:
            df = pd.read_csv(path)
            cols_lower = {c.lower().strip(): c for c in df.columns}
            rename_map = {}
            for target, aliases in {
                dt_target_col: ["datetime", "date", "timestamp", "time"],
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
            required = {dt_target_col, "High", "Low", "Close", "Volume"}
            if required.issubset(df.columns):
                df[dt_target_col] = pd.to_datetime(df[dt_target_col])
                for num_col in ["Open", "High", "Low", "Close", "Volume"]:
                    if num_col in df.columns:
                        df[num_col] = pd.to_numeric(df[num_col], errors="coerce")
                df = df.dropna(subset=[dt_target_col, "High", "Low", "Close", "Volume"]).sort_values(dt_target_col)
                if not df.empty:
                    return df.reset_index(drop=True)
        except Exception:
            continue
    return None


@st.cache_data(ttl=300)
def fetch_daily_data(symbol: str) -> pd.DataFrame | None:
    api_df = fetch_fyers_candles(symbol=symbol, resolution="D", days_back=45)
    if api_df is not None and not api_df.empty:
        return api_df

    return _load_local_csv(
        [
            f"data/daily/{symbol}.csv",
            f"daily/{symbol}.csv",
            f"{symbol}_1D.csv",
        ],
        dt_target_col="Date",
    )


@st.cache_data(ttl=120)
def fetch_intraday_data(symbol: str, resolution: str = "5") -> pd.DataFrame | None:
    api_df = fetch_fyers_candles(symbol=symbol, resolution=resolution, days_back=5)
    if api_df is not None and not api_df.empty:
        last_day = api_df["Datetime"].dt.date.max()
        return api_df[api_df["Datetime"].dt.date == last_day].reset_index(drop=True)

    csv_df = _load_local_csv(
        [
            f"data/intraday/{symbol}.csv",
            f"intraday/{symbol}.csv",
            f"{symbol}_5m.csv",
            f"{symbol}_15m.csv",
        ],
        dt_target_col="Datetime",
    )
    if csv_df is not None and not csv_df.empty:
        last_day = csv_df["Datetime"].dt.date.max()
        return csv_df[csv_df["Datetime"].dt.date == last_day].reset_index(drop=True)
    return None


def run_eod_analysis(stock_universe: list[dict], min_move_pct: float, min_vol_20d: float, report_date: str) -> pd.DataFrame:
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

    fyers_ready = get_fyers_client() is not None

    if is_market_open():
        st.success(f"🟢 मार्केट चालू आहे ({current_dt.strftime('%I:%M:%S %p IST')}) — लाइव्ह इंट्राडे स्कॅनिंग उपलब्ध.")
    else:
        st.info(f"✅ मार्केट बंद झाले आहे ({current_dt.strftime('%I:%M:%S %p IST')}) — अंतिम EOD / सेव्ह केलेला डेटा उपलब्ध आहे.")

    with st.sidebar:
        st.header("⚙️ ग्लोबल सेटिंग्ज")
        if fyers_ready:
            st.success("🔐 Secrets मधील टोकनने Fyers Client तयार आहे.")
        else:
            st.warning("⚠️ Secrets मध्ये Fyers `client_id` / `access_token` सापडले नाहीत किंवा `fyers-apiv3` उपलब्ध नाही.")

        universe_choice = st.selectbox(
            "स्टॉक युनिव्हर्स निवडा",
            options=["F&O Stocks (fno_stocks.csv)", "Nifty 500 (nifty500_stocks.csv)"],
            index=0,
        )
        intraday_res = st.selectbox(
            "इंट्राडे टाइमफ्रेम (Fyers)",
            options=["5", "15"],
            format_func=lambda x: f"{x} मिनिटे ({x}m)",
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
        "📊 Daily EOD Movers (1D CSV / Fyers)",
    ])

    with tab1:
        if PRO_SCREENER_AVAILABLE:
            render_pro_intraday_screener_tab(
                stock_universe=stock_universe,
                fetch_daily_fn=fetch_daily_data,
                fetch_intraday_fn=lambda sym: fetch_intraday_data(sym, resolution=intraday_res),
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
                st.warning("Fyers 1D डेटा किंवा स्थानिक 1D CSV सापडला नाही / दिलेल्या निकषांत स्टॉक्स नाहीत. तुम्ही सेव्ह केलेली CSV फाईल खाली अपलोड करू शकता.")
            else:
                st.dataframe(eod_df, use_container_width=True, hide_index=True)

        uploaded_csv = st.file_uploader("किंवा आधी एक्सपोर्ट केलेली EOD CSV फाईल तपासा", type=["csv"])
        if uploaded_csv is not None:
            up_df = pd.read_csv(uploaded_csv)
            st.dataframe(up_df, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
