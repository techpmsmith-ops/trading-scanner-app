from app import config
from app.models import ScanResult, ScanRun
from app.services import scanner_engine, phase2
from app.services.kronos.kronos_schema import KronosForecastResult
from app.services.kronos.kronos_signal_mapper import map_forecast_to_signal
from fastapi.testclient import TestClient
from app.main import app


def test_full_market_returns_before_kronos_and_focus_runs_separately(db_session, monkeypatch, sample_bars):
    symbols = list(dict.fromkeys([*config.DEFAULT_UNIVERSE, *config.FOCUS_GROUP_SYMBOLS, 'OKLO', 'APLD', 'UUUU']))
    assert len(symbols) == 31
    scanner_engine.ensure_default_universe(db_session, symbols)
    monkeypatch.setattr(scanner_engine, 'fetch_daily_bars', lambda *a, **k: sample_bars)
    monkeypatch.setattr(scanner_engine, 'KRONOS_ENABLED', True)
    def inline_forbidden(*a, **k):
        raise AssertionError('Kronos invoked during technical scan')
    monkeypatch.setattr(scanner_engine, 'forecast_signal', inline_forbidden)

    with TestClient(app) as client:
        response = client.post('/scan/run')
        assert response.status_code == 200, response.text
        run = response.json()
        assert run['status'] == 'completed', run.get('error_message')
        assert run['result_count'] == run['universe_count'] == 31
        assert len(run['results']) == 31
        assert all(not result['kronos_enabled'] for result in run['results'])
        assert all(result['score_total'] >= 0 for result in run['results'])
        print(f"TECHNICAL SCAN: {run['result_count']}/{run['universe_count']} in {run['duration_seconds']}s (synthetic bars)")
        calls = []
        def independent_forecast(symbol, timeframe, bars, *args):
            calls.append(symbol)
            return map_forecast_to_signal(KronosForecastResult(symbol=symbol, timeframe=timeframe, model_name='mock-kronos', forecast_horizon=5, lookback_bars_used=120, predicted_direction='bullish', confidence_score=70, predicted_close_path=[170], predicted_high_low_range={'low':160,'high':175}), 165)
        monkeypatch.setattr(phase2, 'forecast_signal', independent_forecast)
        monkeypatch.setattr(phase2, 'KRONOS_ENABLED', True)
        monkeypatch.setattr(phase2, 'fetch_daily_bars', lambda *a, **k: sample_bars)
        monkeypatch.setattr(phase2, 'score_symbol_news', lambda *a, **k: {'score': 0.0, 'label':'neutral', 'headline_count':0})
        focus_response = client.post('/phase2/focus/generate')
        assert focus_response.status_code == 200, focus_response.text
        focus = focus_response.json()
        assert set(calls) == set(config.FOCUS_GROUP_SYMBOLS)
        assert len(focus) == len(config.FOCUS_GROUP_SYMBOLS)
        assert all(row['scan_run_id'] == run['id'] for row in focus)
        assert all(row['kronos']['forecast']['model_name'] == 'mock-kronos' for row in focus)
        print(f"INDEPENDENT KRONOS PATH: {len(focus)} focus rows, {len(calls)} model calls (mocked inference)")
        saved = client.get('/scan/latest').json()
        assert saved['id'] == run['id'] and saved['result_count'] == 31


def test_upserts_batch_and_updates_existing_rows(db_session, sample_bars):
    from app.models import Ticker, PriceBar
    from app.services.market_data import upsert_price_bars
    from sqlalchemy import event
    ticker = Ticker(symbol="TEST")
    db_session.add(ticker)
    db_session.commit()
    queries = []
    def count_select(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "price_bars" in statement.lower():
            queries.append(statement)
    event.listen(db_session.bind, "before_cursor_execute", count_select)
    try:
        assert upsert_price_bars(db_session, ticker, sample_bars) == len(sample_bars)
        changed = sample_bars.copy()
        changed["close"] += 1
        assert upsert_price_bars(db_session, ticker, changed) == 0
    finally:
        event.remove(db_session.bind, "before_cursor_execute", count_select)
    assert len(queries) == 2
    assert db_session.query(PriceBar).filter_by(ticker_id=ticker.id).count() == len(sample_bars)
    assert db_session.query(PriceBar).filter_by(ticker_id=ticker.id, date=changed.iloc[0]["date"]).one().close == changed.iloc[0]["close"]


def test_crypto_is_deferred_from_equity_scan(db_session, monkeypatch, sample_bars):
    scanner_engine.ensure_default_universe(db_session, ["OKLO", "RVI", "BTC-USD", "ETH-USD", "SOL-USD"])
    seen = []
    def data(symbol, **kwargs):
        seen.append(symbol)
        return sample_bars
    monkeypatch.setattr(scanner_engine, "fetch_daily_bars", data)
    run = scanner_engine.run_scanner(db_session)
    assert seen == ["OKLO"]
    assert run.result_count == run.universe_count == 1
