import json
import os
import time
from datetime import datetime, timedelta, timezone, time as dt_time
import pandas as pd
from fyers_apiv3 import fyersModel

IST = timezone(timedelta(hours=5, minutes=30))
TOKEN_FILE = "token_store.json"
ALERT_STATE_FILE = "bg_alerts_state.json"


def load_config():
    if not os.path.exists(TOKEN_FILE):
        return {}
    with open(TOKEN_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def load_fno_list(csv_path="fno_stocks.csv"):
    out = []
    if os.path.exists(csv_path):
        df = pd.read_csv(csv_path)
        col = df.columns[0]
        for v in df[col].dropna():
            s = str(v).strip()
            if not s:
                continue
            fyers_s = s if s.startswith("NSE:") and s.endswith("-EQ") else f"NSE:{s.replace('NSE:', '').replace('-EQ', '')}-EQ"
            short_s = fyers_s.replace("NSE:", "").replace("-EQ", "")
            out.append((fyers_s, short_s))
    return out


def get_candles(fyers, symbol, resolution, days_back):
    end_dt = datetime.now(IST)
    start_dt = end_dt - timedelta(days=days_back)
    res = fyers.history({
        "symbol": symbol,
        "resolution": resolution,
        "date_format": "1",
        "range_from": start_dt.strftime("%Y-%m-%d"),
        "range_to": end_dt.strftime("%Y-%m-%d"),
        "cont_flag": "1",
    })
    if res.get("s") == "ok" and res.get("candles"):
        df = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
        return df
    return pd.DataFrame()


def send_telegram(bot_token, chat_id, text):
    import requests
    if not bot_token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage",
            json={"chat_id": chat_id.strip(), "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=10,
        )
    except Exception:
        pass


def send_mobile_push(ntfy_topic, title, message):
    import requests
    if not ntfy_topic:
        return
    try:
        topic = ntfy_topic.strip().replace("https://ntfy.sh/", "").strip("/")
        requests.post(
            f"https://ntfy.sh/{topic}",
            data=message.encode("utf-8"),
            headers={"Title": title.encode("utf-8"), "Priority": "high", "Tags": "chart_with_upwards_trend"},
            timeout=10,
        )
    except Exception:
        pass


def main():
    print("Bharat Market Background Worker started (Mon-Fri 09:20 - 09:46 IST)...")
    while True:
        now = datetime.now(IST)
        if now.weekday() < 5 and dt_time(9, 20) <= now.time() <= dt_time(9, 46):
            cfg = load_config()
            cid = cfg.get("client_id", "").strip()
            tok = cfg.get("access_token", "").strip()
            tg_tok = cfg.get("telegram_bot_token", "").strip()
            tg_chat = cfg.get("telegram_chat_id", "").strip()
            ntfy_top = cfg.get("ntfy_topic", "").strip()

            if cid and tok:
                fyers = fyersModel.FyersModel(client_id=cid, is_async=False, token=tok, log_path="")
                today_str = now.strftime("%Y-%m-%d")
                state = {"date": today_str, "sent_keys": [], "alerts": []}
                if os.path.exists(ALERT_STATE_FILE):
                    try:
                        with open(ALERT_STATE_FILE, "r", encoding="utf-8") as f:
                            st_loaded = json.load(f)
                            if st_loaded.get("date") == today_str:
                                state = st_loaded
                    except Exception:
                        pass

                sent = set(state.get("sent_keys", []))
                for fyers_sym, short_sym in load_fno_list():
                    try:
                        df_5m = get_candles(fyers, fyers_sym, "5", 5)
                        if df_5m.empty or len(df_5m) < 12:
                            continue
                        last_day = df_5m["datetime"].dt.date.iloc[-1]
                        day_df = df_5m[df_5m["datetime"].dt.date == last_day].reset_index(drop=True)
                        if len(day_df) < 3:
                            continue
                        c_trig = day_df.iloc[-1]
                        win = df_5m.iloc[-11:-1]
                        avg_vol = float(win["volume"].mean())
                        vol_x = round(float(c_trig["volume"]) / avg_vol, 2) if avg_vol > 0 else 0.0
                        if float(c_trig["close"]) > float(win["high"].max()) and float(c_trig["close"]) > float(c_trig["open"]) and vol_x >= 1.3:
                            t_str = c_trig["datetime"].strftime("%d-%m %H:%M")
                            key = f"{short_sym}|Bullish|{t_str}"
                            if key not in sent:
                                ltp = round(float(c_trig["close"]), 2)
                                msg = f"<b>🟢 Bullish 5m Breakout: {short_sym}</b>\nLTP: <b>₹{ltp}</b> | Vol: <b>{vol_x}x</b> | Time: {t_str}"
                                send_telegram(tg_tok, tg_chat, msg)
                                send_mobile_push(ntfy_top, f"BULLISH: {short_sym} ₹{ltp}", f"5m Breakout | Vol {vol_x}x | {t_str}")
                                sent.add(key)
                                state["alerts"].insert(0, {"time": now.strftime("%I:%M:%S %p"), "stock": short_sym, "bias": "Bullish", "ltp": ltp, "detail": f"5m Vol {vol_x}x ({t_str})"})
                    except Exception:
                        pass

                state["sent_keys"] = list(sent)
                with open(ALERT_STATE_FILE, "w", encoding="utf-8") as f:
                    json.dump(state, f, ensure_ascii=False)

        time.sleep(300)


if __name__ == "__main__":
    main()
