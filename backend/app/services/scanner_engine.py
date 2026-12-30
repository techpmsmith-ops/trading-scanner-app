from datetime import date, datetime
from threading import Lock
from time import perf_counter

from sqlalchemy.orm import Session

from app.config import DEFAULT_TICKER_METADATA, FOCUS_GROUP_SYMBOLS, KRONOS_ENABLED, KRONOS_MAX_SYMBOLS_PER_RUN, SCAN_DEFAULT_LOOKBACK_DAYS
from app.models import ScanResult, ScanRun, Ticker
from app.services.explanations import build_explanation
from app.services.indicators import latest_indicator_snapshot
from app.services.market_data import bars_for_ticker, fetch_daily_bars, upsert_price_bars
from app.services.logging import log_event, log_warning
from app.services.kronos.service import forecast_signal, signal_to_scan_fields
from app.services.phase2 import latest_weights
from app.services.research_portfolio import ensure_research_tickers, sync_share_positions_from_scan
from app.services.risk_reward import estimate_risk_reward
from app.services.scoring import classify_setups, score_result

_scan_lock = Lock()


class ScannerAlreadyRunning(Exception):
    pass


def ensure_default_universe(db: Session, symbols: list[str]) -> None:
    db.query(Ticker).filter(Ticker.symbol == "RVI", Ticker.active.is_(True)).update({"active": False})
    for symbol in symbols:
        normalized = symbol.strip().upper()
        metadata = DEFAULT_TICKER_METADATA.get(normalized, {})
        ticker = db.query(Ticker).filter(Ticker.symbol == normalized).one_or_none()
        if not ticker:
            db.add(
                Ticker(
                    symbol=normalized,
                    name=metadata.get("name"),
                    asset_type=metadata.get("asset_type", "stock"),
                )
            )
        else:
            if not ticker.name and metadata.get("name"):
                ticker.name = metadata["name"]
            if ticker.asset_type == "stock" and metadata.get("asset_type"):
                ticker.asset_type = metadata["asset_type"]
    db.commit()


def run_scanner(db: Session, lookback_days: int = SCAN_DEFAULT_LOOKBACK_DAYS, *, include_kronos: bool = False) -> ScanRun:
    if not _scan_lock.acquire(blocking=False):
        raise ScannerAlreadyRunning("A scanner run is already in progress")
    started = perf_counter()
    try:
        ensure_research_tickers(db)
        # Crypto research is deferred; legacy backtests may have created active
        # ticker records with the default asset_type even for these symbols.
        tickers = (
            db.query(Ticker)
            .filter(
                Ticker.active.is_(True),
                Ticker.asset_type != "crypto",
                ~Ticker.symbol.in_(["BTC-USD", "SOL-USD", "ETH-USD", "RVI"]),
            )
            .order_by(Ticker.symbol.asc())
            .all()
        )
        scan_run = ScanRun(run_date=date.today(), status="running", universe_count=len(tickers), result_count=0)
        db.add(scan_run)
        db.commit()
        db.refresh(scan_run)
        log_event("scan_started", scan_run_id=scan_run.id, universe_count=len(tickers), include_kronos=include_kronos)

        failures: list[str] = []
        results_count = 0
        component_weights = latest_weights(db)
        kronos_symbols_used = 0
        for ticker in tickers:
            try:
                downloaded = fetch_daily_bars(ticker.symbol, lookback_days=lookback_days)
                upsert_price_bars(db, ticker, downloaded)
                bars = bars_for_ticker(db, ticker)
                if len(bars) < 220:
                    raise ValueError("Not enough daily bars for reliable long-term indicators")

                indicators = latest_indicator_snapshot(bars)
                close_price = indicators["close"]
                sync_share_positions_from_scan(db, ticker.symbol, close_price)
                setups, risk_flags = classify_setups(indicators)
                kronos_signal = None
                kronos_fields = {"kronos_enabled": bool(KRONOS_ENABLED and include_kronos)}
                if include_kronos and KRONOS_ENABLED and ticker.symbol in FOCUS_GROUP_SYMBOLS and kronos_symbols_used < KRONOS_MAX_SYMBOLS_PER_RUN:
                    kronos_symbols_used += 1
                    kronos_signal = forecast_signal(ticker.symbol, "1d", bars)
                    kronos_fields = signal_to_scan_fields(kronos_signal)
                scores = score_result(
                    indicators,
                    setups,
                    risk_flags,
                    component_weights=component_weights,
                    kronos_signal=kronos_signal.model_dump() if kronos_signal else None,
                )
                rr = estimate_risk_reward(indicators, setups)
                explanation = build_explanation(ticker.symbol, scores, indicators, setups, risk_flags)
                db.add(
                    ScanResult(
                        scan_run_id=scan_run.id,
                        ticker_id=ticker.id,
                        symbol=ticker.symbol,
                        close_price=close_price,
                        setup_types=setups,
                        risk_flags=risk_flags,
                        indicators=indicators,
                        explanation=explanation,
                        **scores,
                        **rr,
                        **kronos_fields,
                    )
                )
                db.commit()
                results_count += 1
            except Exception as exc:
                db.rollback()
                failures.append(f"{ticker.symbol}: {exc}")
                log_warning("scan_ticker_failed", scan_run_id=scan_run.id, symbol=ticker.symbol, error=str(exc))

        scan_run.completed_at = datetime.utcnow()
        scan_run.result_count = results_count
        scan_run.duration_seconds = round(perf_counter() - started, 3)
        if failures and results_count:
            scan_run.status = "partial_success"
            scan_run.error_message = "\n".join(failures)
        elif failures:
            scan_run.status = "failed"
            scan_run.error_message = "\n".join(failures)
        else:
            scan_run.status = "completed"
        db.commit()
        db.refresh(scan_run)
        log_event(
            "scan_completed",
            scan_run_id=scan_run.id,
            status=scan_run.status,
            result_count=scan_run.result_count,
            universe_count=scan_run.universe_count,
            duration_seconds=scan_run.duration_seconds,
        )
        return scan_run
    finally:
        _scan_lock.release()
