import streamlit as st
import pandas as pd
import numpy as np
from datetime import datetime, time
import pytz

# ==============================================================================
# BHARAT MARKET - PRO INTRADAY & EOD SCREENER MODULE (CLEANED & UPGRADED)
# ==============================================================================
# या मॉड्यूलमध्ये:
# 1. दुबार/अनावश्यक फिल्टर्स (MACD_Signal, BB_Status, Move_x_ATR इ.) काढून टाकले आहेत.
# 2. प्रो-लेव्हल पॅरामीटर्स जोडले आहेत:
#    - Minimum Daily Turnover (₹ Cr) लिक्विडिटीसाठी
#    - Time-of-Day RVOL (1.5x - 2.5x) आणि Candle-to-Candle Volume Spike
#    - PDH / PDL आणि ORH / ORL (Opening Range Breakout) लेव्हल्स
#    - Intraday VWAP + 9 EMA & 20 EMA ट्रेंड अलाइनमेंट + RSI (14) झोन
#    - Time-of-Day Filter (9:30 / 9:45 AM नंतरच सिग्नल)
#    - 5m / 15m Follow-through / Retest Confirmation
#    - Index & Sector Alignment + Over-extended (% Move) ट्रॅप प्रोटेक्शन
# ==============================================================================

IST = pytz.timezone("Asia/Kolkata")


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


def calculate_vwap(intraday_df: pd.DataFrame) -> pd.Series:
    """
    intraday_df मध्ये एकाच दिवसाचा डेटा असावा आणि ['High', 'Low', 'Close', 'Volume'] कॉलम्स असावेत.
    """
    typical_price = (intraday_df["High"] + intraday_df["Low"] + intraday_df["Close"]) / 3.0
    cum_tp_vol = (typical_price * intraday_df["Volume"]).cumsum()
    cum_vol = intraday_df["Volume"].cumsum().replace(0, np.nan)
    return cum_tp_vol / cum_vol


def evaluate_intraday_stock(
    symbol: str,
    sector: str,
    daily_df: pd.DataFrame,
    intraday_df: pd.DataFrame,
    index_trend: str = "Neutral",       # "Bullish", "Bearish", "Neutral"
    sector_trend: str = "Neutral",      # "Bullish", "Bearish", "Neutral"
    min_turnover_cr: float = 25.0,
    min_rvol: float = 1.5,
    max_rvol: float = 5.0,
    or_minutes: int = 15,               # 15m किंवा 30m Opening Range
    start_time_str: str = "09:45",      # 09:30 किंवा 09:45 नंतरच अलर्ट
    max_move_pct: float = 5.0,          # आधीच 5% पेक्षा जास्त धावलेला स्टॉक टाळणे
) -> dict | None:
    """
    प्रत्येक स्टॉकचा Daily (1D) आणि Intraday (5m/15m) डेटा तपासून अचूक Bullish किंवा Bearish सिग्नल देतो.
    """
    if daily_df is None or len(daily_df) < 21 or intraday_df is None or len(intraday_df) < 6:
        return None

    daily_df = daily_df.sort_values("Date").reset_index(drop=True)
    intraday_df = intraday_df.sort_values("Datetime").reset_index(drop=True)

    # 1. मागील दिवसाचे लेव्हल्स (PDH, PDL, Prev Close) आणि 20D सरासरी व्हॉल्यूम
    prev_day = daily_df.iloc[-2]
    pdh = float(prev_day["High"])
    pdl = float(prev_day["Low"])
    prev_close = float(prev_day["Close"])
    avg_20d_vol = float(daily_df["Volume"].iloc[-21:-1].mean())

    # 1D स्ट्रक्चर (20 EMA च्या तुलनेत किंमत)
    daily_df["EMA_20"] = calculate_ema(daily_df["Close"], 20)
    daily_ema20 = float(daily_df["EMA_20"].iloc[-1])

    # 2. इंट्राडे इंडिकेटर्स (VWAP, 9 EMA, 20 EMA, RSI 14)
    intraday_df["VWAP"] = calculate_vwap(intraday_df)
    intraday_df["EMA_9"] = calculate_ema(intraday_df["Close"], 9)
    intraday_df["EMA_20"] = calculate_ema(intraday_df["Close"], 20)
    intraday_df["RSI_14"] = calculate_rsi(intraday_df["Close"], 14)
    intraday_df["Vol_Avg_5"] = intraday_df["Volume"].rolling(5, min_periods=1).mean().shift(1)

    latest = intraday_df.iloc[-1]       # नवीनतम (Follow-through / Confirmation) कॅंडल
    breakout_c = intraday_df.iloc[-2]   # ब्रेकआउट देणारी आधीची कॅंडल

    current_dt = pd.to_datetime(latest["Datetime"])
    cutoff_t = datetime.strptime(start_time_str, "%H:%M").time()

    # ट्रिक 1: Time-of-Day Filter (9:15 ते 9:30/9:45 चा गोंधळ टाळणे)
    if current_dt.time() < cutoff_t:
        return None

    ltp = float(latest["Close"])
    chg_pct = ((ltp - prev_close) / prev_close) * 100.0
    cum_vol_today = float(intraday_df["Volume"].sum())

    # 3. लिक्विडिटी आणि टर्नओव्हर फिल्टर (₹ कोटींमध्ये)
    turnover_cr = (ltp * cum_vol_today) / 1e7
    if turnover_cr < min_turnover_cr:
        return None

    # 4. Time-of-Day RVOL (दिवसाच्या प्रमाणात अपेक्षित व्हॉल्यूमच्या तुलनेत)
    market_open = current_dt.replace(hour=9, minute=15, second=0, microsecond=0)
    elapsed_mins = max((current_dt - market_open).total_seconds() / 60.0, 5.0)
    day_fraction = min(elapsed_mins / 375.0, 1.0)
    expected_vol_till_now = max(avg_20d_vol * day_fraction, 1.0)
    rvol = cum_vol_today / expected_vol_till_now

    if rvol < min_rvol or rvol > max_rvol:
        return None

    # कॅंडल-टू-कॅंडल व्हॉल्यूम स्पाइक (ब्रेकआउट कॅंडलचा व्हॉल्यूम आधीच्या 5 कॅंडल्सपेक्षा जास्त)
    candle_vol_spike = float(breakout_c["Volume"]) / max(float(breakout_c["Vol_Avg_5"] or 1.0), 1.0)
    if candle_vol_spike < 1.2:
        return None

    # 5. Opening Range High (ORH) आणि Opening Range Low (ORL)
    or_end = market_open + pd.Timedelta(minutes=or_minutes)
    or_candles = intraday_df[intraday_df["Datetime"] < or_end]
    if or_candles.empty:
        return None
    orh = float(or_candles["High"].max())
    orl = float(or_candles["Low"].min())

    vwap = float(latest["VWAP"])
    ema9 = float(latest["EMA_9"])
    ema20 = float(latest["EMA_20"])
    rsi = float(latest["RSI_14"]) if not np.isnan(latest["RSI_14"]) else 50.0

    # ट्रिक 4: Over-extended मूव्ह फिल्टर (आधीच खूप धावलेल्या स्टॉकचा पाठलाग टाळणे)
    if abs(chg_pct) > max_move_pct:
        return None

    direction = None
    level_broken = []
    confirmation_status = "Pending"

    # ==========================================================================
    # BULLISH पॅरामीटर्स तपासणी
    # ==========================================================================
    bullish_level = False
    if breakout_c["Close"] > pdh:
        level_broken.append("PDH")
        bullish_level = True
    if breakout_c["Close"] > orh:
        level_broken.append(f"ORH({or_minutes}m)")
        bullish_level = True

    bullish_trend = (
        ltp > vwap
        and ltp > ema9 > ema20
        and ltp > daily_ema20
        and (55.0 <= rsi <= 78.0)
    )

    # ट्रिक 2: पुढच्या कॅंडलने लेव्हलच्या वर टिकून राहणे (Follow-through / Retest Hold)
    bullish_confirmed = (
        (ltp > pdh if "PDH" in level_broken else True)
        and (ltp > orh if f"ORH({or_minutes}m)" in level_broken else True)
        and (ltp >= breakout_c["Low"])
    )

    # ==========================================================================
    # BEARISH पॅरामीटर्स तपासणी
    # ==========================================================================
    bearish_level = False
    if breakout_c["Close"] < pdl:
        level_broken.append("PDL")
        bearish_level = True
    if breakout_c["Close"] < orl:
        level_broken.append(f"ORL({or_minutes}m)")
        bearish_level = True

    bearish_trend = (
        ltp < vwap
        and ltp < ema9 < ema20
        and ltp < daily_ema20
        and (22.0 <= rsi <= 45.0)
    )

    bearish_confirmed = (
        (ltp < pdl if "PDL" in level_broken else True)
        and (ltp < orl if f"ORL({or_minutes}m)" in level_broken else True)
        and (ltp <= breakout_c["High"])
    )

    if bullish_level and bullish_trend and bullish_confirmed:
        direction = "🟢 Bullish"
        confirmation_status = "Confirmed Follow-Through"
    elif bearish_level and bearish_trend and bearish_confirmed:
        direction = "🔴 Bearish"
        confirmation_status = "Confirmed Follow-Through"
    else:
        return None

    # ट्रिक 3: इंडेक्स आणि सेक्टर अलाइनमेंट स्कोरिंग
    align_notes = []
    if direction == "🟢 Bullish":
        if index_trend == "Bullish":
            align_notes.append("Index Aligned")
        if sector_trend == "Bullish":
            align_notes.append("Sector Aligned")
    else:
        if index_trend == "Bearish":
            align_notes.append("Index Aligned")
        if sector_trend == "Bearish":
            align_notes.append("Sector Aligned")

    alignment_tag = " + ".join(align_notes) if align_notes else "Stock Specific"

    return {
        "Direction": direction,
        "Stock": symbol,
        "Sector": sector,
        "LTP": round(ltp, 2),
        "Chg_%": round(chg_pct, 2),
        "Level_Broken": " & ".join(level_broken),
        "RVOL": round(rvol, 2),
        "Candle_Vol_x": round(candle_vol_spike, 2),
        "Turnover_Cr": round(turnover_cr, 1),
        "VWAP_Status": "Above VWAP" if ltp > vwap else "Below VWAP",
        "RSI_14": round(rsi, 1),
        "Confirmation": confirmation_status,
        "Alignment": alignment_tag,
        "Chart": f"https://www.tradingview.com/chart/?symbol=NSE%3A{symbol}",
    }


def render_pro_intraday_screener_tab(
    stock_universe: list[dict],
    fetch_daily_fn,
    fetch_intraday_fn,
    index_trend: str = "Neutral",
    sector_trend_map: dict | None = None,
):
    """
    तुमच्या मुख्य Streamlit app.py मध्ये हा टॅब थेट कॉल करता येईल.
    """
    st.subheader("🎯 Pro Intraday Bullish / Bearish Screener (Clean & High-Accuracy)")

    col1, col2, col3 = st.columns(3)
    with col1:
        min_turnover = st.number_input("किमान Turnover (₹ Cr)", min_value=5.0, max_value=500.0, value=25.0, step=5.0)
        or_mins = st.selectbox("Opening Range (ORH/ORL)", options=[15, 30], index=0)
    with col2:
        min_rvol = st.slider("किमान RVOL (Time-Matched)", min_value=1.0, max_value=3.0, value=1.5, step=0.1)
        start_time = st.selectbox("सुरुवातीची वेळ (Noise Filter)", options=["09:30", "09:45", "10:00"], index=1)
    with col3:
        max_move = st.slider("कमाल % मूव्ह (Chase टाळण्यासाठी)", min_value=2.0, max_value=8.0, value=5.0, step=0.5)
        dir_filter = st.selectbox("दिशा निवडा", options=["दोन्ही (Bullish & Bearish)", "फक्त Bullish", "फक्त Bearish"])

    if st.button("🚀 Pro Intraday स्कॅन सुरू करा", use_container_width=True):
        sector_trend_map = sector_trend_map or {}
        results = []
        progress = st.progress(0)

        for idx, item in enumerate(stock_universe):
            sym = item["symbol"]
            sec = item.get("sector", "General")
            d_df = fetch_daily_fn(sym)
            i_df = fetch_intraday_fn(sym)
            sec_trend = sector_trend_map.get(sec, "Neutral")

            res = evaluate_intraday_stock(
                symbol=sym,
                sector=sec,
                daily_df=d_df,
                intraday_df=i_df,
                index_trend=index_trend,
                sector_trend=sec_trend,
                min_turnover_cr=min_turnover,
                min_rvol=min_rvol,
                or_minutes=or_mins,
                start_time_str=start_time,
                max_move_pct=max_move,
            )
            if res:
                results.append(res)
            progress.progress((idx + 1) / max(len(stock_universe), 1))

        if not results:
            st.info("सध्या दिलेल्या निकषानुसार कोणताही Confirmed स्टॉक सापडला नाही.")
            return

        res_df = pd.DataFrame(results)
        if dir_filter == "फक्त Bullish":
            res_df = res_df[res_df["Direction"] == "🟢 Bullish"]
        elif dir_filter == "फक्त Bearish":
            res_df = res_df[res_df["Direction"] == "🔴 Bearish"]

        bull_df = res_df[res_df["Direction"] == "🟢 Bullish"].sort_values("RVOL", ascending=False)
        bear_df = res_df[res_df["Direction"] == "🔴 Bearish"].sort_values("RVOL", ascending=False)

        st.success(f"🟢 Bullish: {len(bull_df)} | 🔴 Bearish: {len(bear_df)}")
        if not bull_df.empty:
            st.markdown("### 🟢 Confirmed Bullish स्टॉक्स")
            st.dataframe(bull_df, use_container_width=True, hide_index=True)
        if not bear_df.empty:
            st.markdown("### 🔴 Confirmed Bearish स्टॉक्स")
            st.dataframe(bear_df, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    st.set_page_config(page_title="Bharat Market - Pro Screener", layout="wide")
    st.title("Bharat Market — Pro Intraday Screener Module")
    st.info("तुमच्या मुख्य app.py मध्ये `render_pro_intraday_screener_tab()` इम्पोर्ट करून तुमचे Fyers डेटा फीड फंक्शन्स जोडा.")
