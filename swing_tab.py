import datetime
import numpy as np
import pandas as pd
import streamlit as st
from fyers_apiv3 import fyersModel

# ---------------------------------------------------------
# 1. Bullish Candlestick Pattern Detectors (1D Timeframe)
# ---------------------------------------------------------
def detect_bullish_patterns(df: pd.DataFrame) -> list[str]:
    """
    इंडेक्स -1 (ताजी 1D कॅन्डल) वर तयार झालेले प्रमुख Bullish Candlestick Patterns शोधते.
    """
    if len(df) < 3:
        return []

    patterns = []
    c1 = df.iloc[-1]  # Latest candle
    c2 = df.iloc[-2]  # Previous candle

    o1, h1, l1, cl1 = float(c1["open"]), float(c1["high"]), float(c1["low"]), float(c1["close"])
    o2, h2, l2, cl2 = float(c2["open"]), float(c2["high"]), float(c2["low"]), float(c2["close"])

    body1 = abs(cl1 - o1)
    range1 = max(h1 - l1, 1e-9)
    upper_wick1 = h1 - max(o1, cl1)
    lower_wick1 = min(o1, cl1) - l1

    body2 = abs(cl2 - o2)

    # 1. Bullish Marubozu
    if cl1 > o1 and body1 / range1 >= 0.90:
        patterns.append("Bullish Marubozu")

    # 2. Hammer
    if lower_wick1 >= 2.0 * max(body1, 1e-9) and upper_wick1 <= 0.15 * range1 and body1 / range1 >= 0.10:
        patterns.append("Hammer")

    # 3. Inverted Hammer
    if upper_wick1 >= 2.0 * max(body1, 1e-9) and lower_wick1 <= 0.15 * range1 and body1 / range1 >= 0.10:
        patterns.append("Inverted Hammer")

    # 4. Dragonfly Doji
    if body1 / range1 <= 0.05 and lower_wick1 >= 0.65 * range1 and upper_wick1 <= 0.05 * range1:
        patterns.append("Dragonfly Doji")

    # 5. Bullish Engulfing
    if cl2 < o2 and cl1 > o1 and o1 <= cl2 and cl1 >= o2 and body1 > body2:
        patterns.append("Bullish Engulfing")

    # 6. Piercing Line
    mid2 = (o2 + cl2) / 2.0
    if cl2 < o2 and cl1 > o1 and o1 < l2 and cl1 > mid2 and cl1 < o2:
        patterns.append("Piercing Line")

    # 7. Bullish Harami
    if cl2 < o2 and cl1 > o1 and h1 <= o2 and l1 >= cl2 and body1 < body2:
        patterns.append("Bullish Harami")

    # 8. Morning Star (3-candle pattern)
    if len(df) >= 3:
        c3 = df.iloc[-3]
        o3, h3, l3, cl3 = float(c3["open"]), float(c3["high"]), float(c3["low"]), float(c3["close"])
        body3 = abs(cl3 - o3)
        mid3 = (o3 + cl3) / 2.0
        if (
            cl3 < o3
            and body3 > range1 * 0.4
            and body2 < body3 * 0.4
            and max(o2, cl2) < cl3
            and cl1 > o1
            and cl1 >= mid3
        ):
            patterns.append("Morning Star")

    return patterns


# ---------------------------------------------------------
# 2. Breakout + Retest + High Volume Logic (6 Months / ~126 Trading Days)
# ---------------------------------------------------------
def check_breakout_retest_swing(
    df: pd.DataFrame,
    lookback_days: int = 126,
    vol_mult: float = 1.5,
    retest_tol_pct: float = 1.5,
) -> dict | None:
    """
    निकष:
    - 1D timeframe वर गेल्या ~6 महिन्यांच्या (lookback_days) उच्चांकावर (Swing High) मोठ्या volume सोबत breakout.
    - Breakout नंतर त्याच लेवल ला retest (tolerance आत).
    - ताज्या कॅन्डलवर किमान एक Bullish Candlestick Pattern तयार झालेला असावा.
    """
    # किमान lookback + 10 कॅन्डल आवश्यक
    min_bars = lookback_days + 10
    if df is None or len(df) < min_bars:
        return None

    df = df.copy().reset_index(drop=True)
    df["vol_sma20"] = df["volume"].rolling(20).mean()

    bullish_patterns = detect_bullish_patterns(df)
    if not bullish_patterns:
        return None

    latest_idx = len(df) - 1
    latest_bar = df.iloc[latest_idx]

    # Retest window: गेल्या 2 ते 15 दिवसांत breakout झाला असावा आणि अलीकडे retest झालेला असावा
    search_start = max(lookback_days, latest_idx - 15)
    search_end = latest_idx  # latest_idx वर retest + bullish pattern अपेक्षित

    for b_idx in range(search_start, search_end):
        # Breakout च्या आधीच्या ~6 महिन्यांची (lookback_days) कमाल पातळी
        prior_window = df.iloc[max(0, b_idx - lookback_days) : b_idx]
        if len(prior_window) < 60:
            continue

        resistance_level = float(prior_window["high"].max())
        b_bar = df.iloc[b_idx]
        b_vol_sma = float(b_bar["vol_sma20"]) if pd.notna(b_bar["vol_sma20"]) and b_bar["vol_sma20"] > 0 else 0.0

        # Breakout अट: close किंवा high ने resistance पार केला आणि volume मोठा होता
        had_breakout = (
            float(b_bar["close"]) > resistance_level
            and b_vol_sma > 0
            and float(b_bar["volume"]) >= vol_mult * b_vol_sma
        )
        if not had_breakout:
            continue

        # Breakout नंतरच्या दिवसांत (latest_bar पर्यंत) retest तपासणी
        post_bars = df.iloc[b_idx + 1 : latest_idx + 1]
        if post_bars.empty:
            continue

        tol = resistance_level * (retest_tol_pct / 100.0)
        retested = any(
            (float(row["low"]) <= resistance_level + tol) and (float(row["close"]) >= resistance_level - tol)
            for _, row in post_bars.iterrows()
        )

        # ताज्या कॅन्डलवर support/level टिकून राहणे
        latest_holds_level = (
            float(latest_bar["low"]) <= resistance_level + (tol * 1.5)
            and float(latest_bar["close"]) >= resistance_level - tol
        )

        if retested and latest_holds_level:
            latest_vol_ratio = (
                float(latest_bar["volume"]) / float(latest_bar["vol_sma20"])
                if pd.notna(latest_bar["vol_sma20"]) and latest_bar["vol_sma20"] > 0
                else 0.0
            )
            return {
                "Breakout Date": str(pd.to_datetime(b_bar["date"]).date()),
                "Resistance / Retest Level": round(resistance_level, 2),
                "LTP (Close)": round(float(latest_bar["close"]), 2),
                "Breakout Vol (xAvg)": round(float(b_bar["volume"]) / b_vol_sma, 2),
                "Latest Vol (xAvg)": round(latest_vol_ratio, 2),
                "Bullish Patterns": ", ".join(bullish_patterns),
            }

    return None


# ---------------------------------------------------------
# 3. Fyers Historical Data Fetcher (1D)
# ---------------------------------------------------------
@st.cache_data(ttl=900, show_spinner=False)
def fetch_fyers_1d_history(fyers_client: fyersModel.FyersModel, symbol: str, days_back: int = 260) -> pd.DataFrame:
    """
    Fyers v3 API वरून 1D (resolution='1D') ऐतिहासिक डेटा आणते.
    """
    end_dt = datetime.datetime.now()
    start_dt = end_dt - datetime.timedelta(days=days_back)

    payload = {
        "symbol": symbol,
        "resolution": "1D",
        "date_format": "1",
        "range_from": start_dt.strftime("%Y-%m-%d"),
        "range_to": end_dt.strftime("%Y-%m-%d"),
        "cont_flag": "1",
    }

    resp = fyers_client.history(data=payload)
    if not resp or resp.get("s") != "ok" or not resp.get("candles"):
        return pd.DataFrame()

    cols = ["epoch", "open", "high", "low", "close", "volume"]
    df = pd.DataFrame(resp["candles"], columns=cols)
    df["date"] = pd.to_datetime(df["epoch"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    return df[["date", "open", "high", "low", "close", "volume"]].sort_values("date").reset_index(drop=True)


# ---------------------------------------------------------
# 4. 3rd Tab Renderer: Nifty 500 Swing Breakout + Retest
# ---------------------------------------------------------
def render_nifty500_swing_tab(
    fyers_client: fyersModel.FyersModel | None,
    nifty500_symbols: list[str],
):
    """
    existing Streamlit Screener मध्ये 3rd टॅब म्हणून वापरा:
    tab1, tab2, tab3 = st.tabs([...])
    with tab3:
        render_nifty500_swing_tab(fyers, NIFTY_500_SYMBOLS)
    """
    st.subheader("🚀 Nifty 500 Swing Trade — 6M Breakout + Retest + Bullish Patterns (1D)")

    if fyers_client is None:
        st.warning("कृपया आधी Fyers Access Token सक्रिय करा.")
        return

    if not nifty500_symbols:
        st.error("Nifty 500 symbols यादी रिक्त आहे (`nifty500_symbols` पास करा).")
        return

    col1, col2, col3 = st.columns(3)
    with col1:
        lookback_days = st.slider("६ महिने Lookback (Trading Days)", min_value=100, max_value=160, value=126, step=5)
    with col2:
        vol_mult = st.slider("Breakout किमान Volume (x20-Day Avg)", min_value=1.2, max_value=5.0, value=1.8, step=0.1)
    with col3:
        retest_tol_pct = st.slider("Retest Tolerance (%)", min_value=0.5, max_value=4.0, value=1.5, step=0.25)

    run_scan = st.button("🔍 Nifty 500 Swing Scan सुरू करा", type="primary")
    if not run_scan:
        return

    matches = []
    progress = st.progress(0)
    status = st.empty()
    total = len(nifty500_symbols)

    for idx, sym in enumerate(nifty500_symbols):
        status.text(f"Scanning {idx + 1}/{total}: {sym}")
        df = fetch_fyers_1d_history(fyers_client, sym, days_back=280)
        res = check_breakout_retest_swing(
            df,
            lookback_days=lookback_days,
            vol_mult=vol_mult,
            retest_tol_pct=retest_tol_pct,
        )
        if res:
            matches.append({"Symbol": sym, **res})
        progress.progress((idx + 1) / total)

    status.empty()
    progress.empty()

    if not matches:
        st.info("सध्याच्या निकषांनुसार कोणताही Nifty 500 स्टॉक आढळला नाही.")
        return

    out_df = pd.DataFrame(matches)
    st.success(f"एकूण {len(out_df)} स्टॉक्स सापडले:")
    st.dataframe(out_df, use_container_width=True, hide_index=True)


# ---------------------------------------------------------
# 5. Existing Screener मध्ये 3rd Tab जोडण्याचे उदाहरण
# ---------------------------------------------------------
# तुमच्या मुख्य app.py मध्ये खालीलप्रमाणे जोडा:
#
# tab1, tab2, tab3 = st.tabs([
#     "🕯️ 1D Candlestick + 5m Confirmation",
#     "📰 शनिवार-रविवार न्यूज",
#     "🚀 Nifty 500 Swing Breakout & Retest",
# ])
#
# with tab1:
#     ... # तुमचा existing 1st tab कोड
#
# with tab2:
#     ... # तुमचा existing 2nd tab कोड
#
# with tab3:
#     render_nifty500_swing_tab(fyers_client=fyers, nifty500_symbols=NIFTY_500_SYMBOLS)
