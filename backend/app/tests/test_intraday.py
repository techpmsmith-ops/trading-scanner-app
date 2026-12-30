import pandas as pd
import pytest
from app.services.intraday import completed_bars, ET, STEP

def test_intraday_freshness_and_session():
    start = pd.Timestamp("2026-12-30 09:30",tz=ET)
    session = {"start":start.timestamp(),"end":(start+78*STEP).timestamp()}
    idx = pd.date_range(start-pd.Timedelta(days=1),periods=78,freq=STEP).append(pd.date_range(start,periods=78,freq=STEP))
    data = pd.DataFrame(100,index=idx,columns="Open High Low Close Volume".split())
    now = start+52*STEP
    bars, stamp = completed_bars(data,session,now)
    assert stamp == now and bars.timestamp.iloc[-1] == (now-STEP).tz_localize(None)
    for bad in [data.drop(now-STEP),data.drop(now-3*STEP)]:
        with pytest.raises(ValueError):
            completed_bars(bad,session,now)
    for badtime in [start,start+77*STEP]:
        with pytest.raises(ValueError):
            completed_bars(data,session,badtime)


def test_no_trade_reasons():
    from app.services.intraday import stand_aside
    frame = pd.DataFrame({"timestamp":pd.date_range("2026-12-30 09:30", periods=6, freq=STEP),
                          "open":[100]*6,"close":[101]*6})
    assert "no clear" in stand_aside(frame, "neutral")
    assert "Waiting" in stand_aside(frame[:4], "bullish")
    assert "5-minute" in stand_aside(frame, "bearish")
    assert "unverified" in stand_aside(frame, "bullish")
    frame.loc[3,"open"] = 102
    assert "15-minute" in stand_aside(frame, "bullish")


def test_minute_ignores_open_bar_and_rejects_stale():
    from app.services.intraday import minute_check
    idx = pd.date_range("2026-12-30 10:10", periods=3, freq="min", tz=ET)
    frame = pd.DataFrame({"Open":[99,100,101],"Close":[100,101,95],"Volume":[10,12,9]},index=idx)
    assert minute_check(frame,idx[-1])["minute"] == "bullish"
    with pytest.raises(ValueError):
        minute_check(frame,idx[-1]+STEP)
