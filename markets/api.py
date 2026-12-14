"""HTTP endpoints for the markets module. The API only reads what markets.worker produces,
except POST /market/refresh, which queues a job for the worker to pick up."""

import datetime

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

import database_models
from database import session
from markets import data, indicators, patterns
from markets.config import MIN_RISK_REWARD, STRONG_MIN_WIN_RATE, TIMEFRAMES

router = APIRouter(prefix="/market")
CHART_BARS = {"hourly": 120, "daily": 250, "weekly": 156}
REFRESH_JOBS = ("scan_hourly", "scan_daily", "scan_weekly", "fundamentals", "universe",
                "train_hourly", "train_daily", "train_weekly")


def get_db():
    db = session()
    try:
        yield db
    finally:
        db.close()


def _check_timeframe(timeframe: str):
    if timeframe not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"timeframe must be one of {', '.join(TIMEFRAMES)}")


def _instrument(inst) -> dict:
    return {"id": inst.id, "symbol": inst.symbol, "name": inst.name, "exchange": inst.exchange,
            "asset_type": inst.asset_type, "sector": inst.sector, "is_fno": bool(inst.is_fno)}


def _signal(sig, inst, detail: bool = False) -> dict:
    now = datetime.datetime.now(datetime.timezone.utc)
    out = {
        "id": sig.id, "timeframe": sig.timeframe, "action": sig.action, "tier": sig.tier, "confidence": sig.confidence,
        "technical_score": sig.technical_score, "fundamental_score": sig.fundamental_score,
        "entry": sig.entry, "stop_loss": sig.stop_loss, "target": sig.target, "risk_reward": sig.risk_reward,
        "via_futures": bool(sig.via_futures), "reasons": sig.reasons or [],
        "sentiment": (sig.fundamentals or {}).get("sentiment"),
        "model": (sig.technicals or {}).get("model"),
        "backtest_win_rate": (sig.technicals or {}).get("backtest_win_rate"),
        "backtest_avg_r": (sig.technicals or {}).get("backtest_avg_r"),
        "backtest_calls": (sig.technicals or {}).get("backtest_calls"),
        "backtest_days_to_win": (sig.technicals or {}).get("backtest_days_to_win"),
        "base_win_rate": (sig.technicals or {}).get("base_win_rate"),
        "expected_r": (sig.technicals or {}).get("expected_r"),
        "expected_profit": _expected_profit(sig),
        "hold_bars": (sig.technicals or {}).get("hold_bars"),
        "threshold": (sig.technicals or {}).get("threshold"),
        "bar_time": (sig.technicals or {}).get("bar_time"),
        "generated_at": sig.generated_at, "valid_until": sig.valid_until,
        "is_stale": bool(sig.is_stale), "expired": sig.valid_until < now,
        "instrument": _instrument(inst),
    }
    if detail:
        out["technicals"] = sig.technicals
    return out


def _expected_profit(sig) -> float | None:
    """Expected R x risk per unit: the regressor's average profit for this trade, in price."""
    exp_r = (sig.technicals or {}).get("expected_r")
    return round(exp_r * abs(sig.entry - sig.stop_loss), 2) if exp_r is not None else None


@router.get("/signals")
def list_signals(
    timeframe: str = "daily",
    action: str | None = None,
    asset_type: str | None = None,
    sector: str | None = None,
    min_confidence: float = 0.0,
    db: Session = Depends(get_db),
):
    _check_timeframe(timeframe)
    q = (db.query(database_models.market_signals, database_models.market_instruments)
         .join(database_models.market_instruments, database_models.market_instruments.id == database_models.market_signals.instrument_fk)
         .filter(database_models.market_signals.timeframe == timeframe,
                 database_models.market_signals.confidence >= min_confidence))
    if action:
        q = q.filter(database_models.market_signals.action == action.upper())
    if asset_type:
        q = q.filter(database_models.market_instruments.asset_type == asset_type)
    if sector:
        q = q.filter(database_models.market_instruments.sector == sector)
    rows = q.order_by(database_models.market_signals.tier, database_models.market_signals.confidence.desc()).all()
    # Within a tier, follow the scanner's ranking (expected move when the back-test supports it).
    def rank(sig):
        value = (sig.technicals or {}).get("rank")
        return value if value is not None else sig.confidence

    rows.sort(key=lambda row: (row[0].tier, -rank(row[0])))
    return [_signal(sig, inst) for sig, inst in rows]


@router.get("/signals/{signal_id}")
def read_signal(signal_id: int, db: Session = Depends(get_db)):
    row = (db.query(database_models.market_signals, database_models.market_instruments)
           .join(database_models.market_instruments, database_models.market_instruments.id == database_models.market_signals.instrument_fk)
           .filter(database_models.market_signals.id == signal_id).first())
    if not row:
        raise HTTPException(status_code=404, detail="Signal not found")
    sig, inst = row
    out = _signal(sig, inst, detail=True)
    fund = db.query(database_models.market_fundamentals).filter(database_models.market_fundamentals.instrument_fk == inst.id).first()
    out["fundamentals"] = None if not fund else {
        "score": fund.score, "sentiment": fund.sentiment, "metrics": fund.metrics,
        "news": fund.news or [], "updated_at": fund.updated_at,
    }
    return out


def _num(v):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), 4)


@router.get("/chart/{instrument_id}")
def read_chart(instrument_id: int, timeframe: str = "daily", db: Session = Depends(get_db)):
    _check_timeframe(timeframe)
    inst = db.get(database_models.market_instruments, instrument_id)
    if not inst:
        raise HTTPException(status_code=404, detail="Instrument not found")
    frame = data.history(timeframe, [inst.yahoo_ticker], update=False).get(inst.yahoo_ticker)
    if frame is None or frame.empty:
        raise HTTPException(status_code=404, detail="No cached price history yet; run the market worker")
    df = indicators.add_indicators(frame)
    analysis = patterns.analyze(df.iloc[-TIMEFRAMES[timeframe]["window"]:])
    cols = ("open", "high", "low", "close", "volume", "sma20", "sma50", "sma200", "bb_upper", "bb_lower", "rsi", "macd", "macd_signal")
    tail = df.iloc[-CHART_BARS[timeframe]:]
    bars = [{"t": ts.isoformat(), **{c: _num(row[c]) for c in cols}} for ts, row in tail.iterrows()]
    # Channel lines run across the pattern window, i.e. the last `window` bars of the chart.
    return {"instrument": _instrument(inst), "timeframe": timeframe, "bars": bars,
            "window": min(TIMEFRAMES[timeframe]["window"], len(bars)),
            "levels": analysis.levels, "patterns": analysis.patterns}


@router.get("/status")
def read_status(db: Session = Depends(get_db)):
    jobs = db.query(database_models.market_jobs).order_by(database_models.market_jobs.id.desc()).limit(200).all()
    last = {}
    for j in jobs:
        if j.job not in last and j.status in ("done", "failed"):
            last[j.job] = {"status": j.status, "finished_at": j.finished_at,
                           "error": (j.detail or {}).get("error") if j.status == "failed" else None}
    pending = [{"id": j.id, "job": j.job, "status": j.status, "created_at": j.created_at}
               for j in jobs if j.status in ("requested", "running")]
    models = {}
    for run in db.query(database_models.market_model_runs).order_by(database_models.market_model_runs.id.desc()).all():
        if run.timeframe not in models and _deployed(run):
            models[run.timeframe] = {"trained_at": run.trained_at, "metrics": run.metrics}
    return {"last_runs": last, "pending": pending, "models": models}


def _deployed(run) -> bool:
    """Whether a model run's model was saved (runs from before the flag existed always were)."""
    return (run.metrics or {}).get("deployed", True)


@router.get("/performance")
def read_performance(timeframe: str = "daily", db: Session = Depends(get_db)):
    """Back-test metrics of the latest model run for one timeframe (all measured out of sample)."""
    if timeframe not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unknown timeframe {timeframe}")
    runs = (db.query(database_models.market_model_runs)
            .filter(database_models.market_model_runs.timeframe == timeframe)
            .order_by(database_models.market_model_runs.id.desc()).all())
    run = next((r for r in runs if _deployed(r)), None)
    if run is None:
        raise HTTPException(status_code=404, detail=f"The {timeframe} model hasn't been trained yet")
    # Retrains after the model in use whose model wasn't saved because the saved one was better.
    skipped = [{"trained_at": r.trained_at, "reason": r.metrics.get("kept_reason")}
               for r in runs if r.id > run.id and not _deployed(r)]
    cfg = TIMEFRAMES[timeframe]
    return {"timeframe": timeframe, "trained_at": run.trained_at, "metrics": run.metrics, "skipped_retrains": skipped,
            "label": {"hold_bars": cfg["hold"], "min_risk_reward": MIN_RISK_REWARD,
                      "min_win_rate": STRONG_MIN_WIN_RATE}}


@router.get("/sectors")
def list_sectors(db: Session = Depends(get_db)):
    rows = db.query(database_models.market_instruments.sector).filter(database_models.market_instruments.is_active == 1).distinct().all()
    return sorted(r[0] for r in rows if r[0])


def _user_capabilities(user_id: int, db: Session) -> set[str]:
    user = db.get(database_models.User, user_id)
    if not user or not user.usergroup_fk:
        return set()
    group = db.get(database_models.usergroup, user.usergroup_fk)
    ids = ((group.capabilitymaster_fk or {}).get("capability_ids", [])) if group else []
    if not ids:
        return set()
    return {r.name for r in db.query(database_models.capabilitymaster).filter(database_models.capabilitymaster.id.in_(ids)).all()}


@router.post("/refresh")
def request_refresh(job: str, userid_fk: int, db: Session = Depends(get_db)):
    if job not in REFRESH_JOBS:
        raise HTTPException(status_code=400, detail=f"job must be one of {', '.join(REFRESH_JOBS)}")
    if "manage_market_signals" not in _user_capabilities(userid_fk, db):
        raise HTTPException(status_code=403, detail="manage_market_signals capability required")
    already = db.query(database_models.market_jobs).filter(
        database_models.market_jobs.job == job, database_models.market_jobs.status.in_(("requested", "running"))).first()
    if already:
        return {"id": already.id, "job": job, "status": already.status, "message": "Already queued"}
    row = database_models.market_jobs(job=job, status="requested", requested_by=userid_fk)
    db.add(row)
    db.commit()
    return {"id": row.id, "job": job, "status": row.status,
            "message": "Queued; the market worker picks it up within 30 seconds"}
