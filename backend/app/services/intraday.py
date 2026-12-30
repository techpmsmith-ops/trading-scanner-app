"""On-demand regular-session five-minute research forecasts."""
import pandas as pd
import yfinance as yf
from app.config import KRONOS_LOOKBACK_BARS
from app.services.kronos.service import forecast_signal

ET = "America/New_York"
STEP = pd.Timedelta(minutes=5)


def completed_bars(frame, regular, now):
    start, end = [pd.Timestamp(regular[k], unit="s", tz=ET) for k in ("start", "end")]
    if not start + STEP <= now < end:
        raise ValueError("Waiting for a completed regular-session bar.")
    boundary = now.floor("5min")
    if boundary + 3 * STEP > end:
        raise ValueError("Less than 15 minutes left in this session.")
    frame = frame.copy()
    frame.index = frame.index.tz_convert(ET)
    frame = frame.loc[frame.index < boundary].tail(KRONOS_LOOKBACK_BARS)
    idx = frame.index
    if len(idx) < KRONOS_LOOKBACK_BARS or idx[-1] != boundary - STEP:
        raise ValueError("Missing or stale five-minute data. No forecast.")
    if not idx.is_monotonic_increasing or not idx.is_unique or (idx != idx.floor("5min")).any():
        raise ValueError("Invalid bar timestamps.")
    if any(b - a != STEP for a, b in zip(idx, idx[1:]) if a.date() == b.date()):
        raise ValueError("Missing five-minute bars.")
    frame.columns = frame.columns.str.lower()
    frame = frame[["open","high","low","close","volume"]].astype(float)
    if not frame.abs().lt(float("inf")).all().all():
        raise ValueError("Incomplete price or volume data.")
    frame.index = idx.tz_localize(None)
    return frame.rename_axis("timestamp").reset_index(), boundary


def intraday(symbol):
    ticker = yf.Ticker(symbol)
    data = ticker.history(period="5d", interval="5m", prepost=False, auto_adjust=False, timeout=12)
    regular = ticker.history_metadata["currentTradingPeriod"]["regular"]
    bars, as_of = completed_bars(data, regular, pd.Timestamp.now(tz=ET))
    forecast = forecast_signal(symbol, "5m", bars, 3).forecast
    if forecast.error or len(forecast.predicted_close_path) != 3:
        raise ValueError("Kronos forecast unavailable.")
    if pd.Timestamp.now(tz=ET) >= as_of + STEP:
        raise ValueError("Inputs expired during inference. Refresh.")
    minute = {}
    reason = stand_aside(bars, forecast.predicted_direction)
    try:
        frame = ticker.history(period="1d", interval="1m", prepost=False, auto_adjust=False, timeout=8)
        now = pd.Timestamp.now(tz=ET)
        minute = minute_check(frame, now)
        if minute["minute"] != forecast.predicted_direction or minute["minute"] == "neutral":
            reason = "The latest completed minute does not confirm the forecast."
        elif reason.startswith("Direction agrees"):
            reason = "Timing agrees. Live bid, ask and execution costs remain unverified."
    except Exception:
        reason = "Fresh one-minute data unavailable."
    if pd.Timestamp.now(tz=ET) >= as_of + STEP:
        raise ValueError("Forecast inputs expired. Refresh.")
    return {**minute,"target":forecast.predicted_close_path[-1],"decision":"No trade", "reason":reason, "symbol":symbol, "as_of":as_of.isoformat(), "until":(as_of+3*STEP).isoformat(),
            "direction":forecast.predicted_direction,"price_range":forecast.predicted_high_low_range,
            "interval":"5m","source":"Yahoo Finance","research_only":True}


def stand_aside(bars, direction):
    if direction not in ("bullish", "bearish"):
        return "Kronos has no clear direction."
    session = bars[bars.timestamp.dt.date == bars.timestamp.iloc[-1].date()]
    if len(session) < 6:
        return "Waiting for 30 minutes of session data."
    sign = 1 if direction == "bullish" else -1
    for window in (1, 3, 6):
        change = session.close.iloc[-1] - session.open.iloc[-window]
        if sign * change <= 0:
            return f"{window * 5}-minute price movement does not confirm Kronos."
    return "Direction agrees, but one-minute timing, live spreads and execution costs are unverified."


def minute_check(frame, now):
    import math
    boundary = now.floor("min")
    data = frame.tz_convert(ET)
    recent = data.loc[data.index < boundary].tail(2)
    expected = pd.date_range(end=boundary - pd.Timedelta(minutes=1), periods=2, freq="min")
    if not recent.index.equals(expected) or expected[0].date() != now.date():
        raise ValueError("Two current completed minutes required.")
    a, b = recent.Close.tolist()
    o = recent.Open.iloc[-1]
    if not all(math.isfinite(x) and x > 0 for x in [a,b,o,*recent.Volume]):
        raise ValueError("Missing prices or volume.")
    direction = "bullish" if b > max(a,o) else "bearish" if b < min(a,o) else "neutral"
    return {"minute":direction, "minute_end":boundary.isoformat(),"last":float(b)}
