"""Scores every active instrument for one timeframe and replaces that timeframe's cards.

Gate: the model's probability for a side must reach that side's cut-off, which training chose
from walk-forward results (a side with no proven edge gets no cut-off and no cards). Before a
model exists, rule-based scoring is used with MIN_CONFIDENCE as the cut-off.

Confidence shown on the card:
  hourly        technical probability; fresh strongly negative news vetoes a BUY
  daily/weekly  TECHNICAL_WEIGHT x technical + (1 - TECHNICAL_WEIGHT) x fundamental, and a
                fundamental score strongly against the trade (< FUNDAMENTAL_VETO) vetoes it
A card also needs stop/target levels giving risk:reward >= MIN_RISK_REWARD.

Expected move (when training kept the regressor for this timeframe):
  - the classifier and the regressor must agree on direction, or there is no card
  - the target stays at S/R / Fibonacci levels: the regressor predicts the average outcome of
    similar setups (losers included), typically 0.1-0.6 ATR, so it can't serve as a price target
  - a strong card also needs the predicted move to clear the side's back-tested move floor
  - the watchlist is ranked by expected move if the back-test showed that ordering picks
    winners at least as well as ranking by probability

Tiers:
  strong     the technical probability reached the side's proven cut-off
  watchlist  the WATCHLIST_SIZE best remaining setups per side (model leaning that way, at
             least one supporting pattern), shown as research ideas with no proven edge

Short selling in the Indian cash market is intraday-only for retail traders, so a daily or
weekly SHORT is offered only where futures exist (F&O stocks and commodities) and is
labelled "via futures".
"""

import datetime
import logging

import numpy as np
from sqlalchemy.orm import Session

import database_models
from markets import context, data, indicators, model
from markets.config import MIN_CONFIDENCE, MIN_RISK_REWARD, TECHNICAL_WEIGHT, TIMEFRAMES
from markets.features import features_at

log = logging.getLogger(__name__)
NEWS_VETO = -0.4
FUNDAMENTAL_VETO = 0.3
WATCHLIST_SIZE = 10      # per side, per timeframe


def _trade_levels(action: int, close: float, atr: float, levels: dict):
    """Entry, stop and target from S/R and Fibonacci levels; None if no target clears MIN_RISK_REWARD."""
    supports = sorted(levels.get("support", []), reverse=True)
    resistances = sorted(levels.get("resistance", []))
    fibs = list(levels.get("fibonacci", {}).values())

    if action == 1:
        near = [s for s in supports if close - s <= 2.5 * atr]
        stop = (near[0] - 0.25 * atr) if near else close - 1.5 * atr
        stop = min(stop, close - 0.5 * atr)
        candidates = sorted({*resistances, *[f for f in fibs if f > close]})
        candidates = [c for c in candidates if c > close] + [close + 3 * atr]
    else:
        near = [r for r in resistances if r - close <= 2.5 * atr]
        stop = (near[0] + 0.25 * atr) if near else close + 1.5 * atr
        stop = max(stop, close + 0.5 * atr)
        candidates = sorted({*supports, *[f for f in fibs if f < close]}, reverse=True)
        candidates = [c for c in candidates if c < close] + [close - 3 * atr]

    risk = abs(close - stop)
    if not risk:
        return None
    ok = [t for t in candidates if abs(t - close) / risk >= MIN_RISK_REWARD]
    if not ok:
        return None
    target = ok[0]
    return round(close, 2), round(stop, 2), round(target, 2), round(abs(target - close) / risk, 2)


def _fundamental_reasons(fund) -> list[str]:
    if not fund or not fund.metrics:
        return []
    m, out = fund.metrics, []
    if m.get("profit_growth_yoy") is not None:
        out.append(f"Quarterly profit {m['profit_growth_yoy'] * 100:+.0f}% YoY")
    if m.get("revenue_growth_yoy") is not None:
        out.append(f"Quarterly revenue {m['revenue_growth_yoy'] * 100:+.0f}% YoY")
    if fund.sentiment is not None and m.get("headline_count"):
        mood = "positive" if fund.sentiment > 0.15 else "negative" if fund.sentiment < -0.15 else "neutral"
        out.append(f"News sentiment {mood} ({m['headline_count']} headlines, 7 days)")
    for ev in (m.get("events") or [])[:1]:
        out.append(f"NSE {ev['kind']}: {ev['title']}")
    return out


def _technical_snapshot(row) -> dict:
    keys = ("close", "sma20", "sma50", "sma200", "ema20", "ema50", "rsi", "macd", "macd_signal",
            "bb_upper", "bb_lower", "bb_pct_b", "atr", "vol_ratio", "obv_slope")
    return {k: (round(float(row[k]), 4) if row.get(k) is not None and np.isfinite(row[k]) else None) for k in keys}


def scan(db: Session, timeframe: str, update: bool = True) -> dict:
    cfg = TIMEFRAMES[timeframe]
    instruments = db.query(database_models.market_instruments).filter(database_models.market_instruments.is_active == 1).all()
    by_ticker = {i.yahoo_ticker: i for i in instruments}
    frames = data.history(timeframe, list(by_ticker), update=update)
    contexts = context.build(timeframe, frames, instruments, update=update)
    bundle = model.load(timeframe)
    thresholds = bundle["thresholds"] if bundle else {1: MIN_CONFIDENCE, -1: MIN_CONFIDENCE}
    funds = {f.instrument_fk: f for f in db.query(database_models.market_fundamentals).all()}
    now = datetime.datetime.now(datetime.timezone.utc)
    valid_until = now + datetime.timedelta(hours=cfg["valid_hours"])
    stale_cutoff = now - datetime.timedelta(hours=cfg["valid_hours"] * 3 if timeframe != "weekly" else 24 * 14)

    candidates, scanned, skipped_stale = [], 0, 0
    for ticker, inst in by_ticker.items():
        frame = frames.get(ticker)
        if frame is None or len(frame) < 60:
            continue
        if frame.index[-1] < stale_cutoff:
            skipped_stale += 1     # no fresh bars (holiday, delisting, feed gap): don't suggest on old data
            continue
        df = indicators.add_indicators(frame)
        feats, analysis = features_at(df, len(df) - 1, cfg["window"], contexts.get(ticker))
        probs = model.predict(bundle, feats) if bundle else model.rule_probabilities(analysis)
        move = model.expected_move(bundle, feats)       # ATRs, signed; None without a kept regressor
        scanned += 1

        fund = funds.get(inst.id)
        f_score = fund.score if fund and fund.score is not None else None
        best = None
        for action in (1, -1):
            if action == -1 and timeframe != "hourly" and not inst.is_fno:
                continue
            tech = probs.get(action, 0.0)
            if tech <= probs.get(-action, 0.0):
                continue       # the model leans the other way
            if move is not None and move * action <= 0:
                continue       # the regressor expects a move the other way
            conf = tech
            if timeframe != "hourly" and f_score is not None:
                f_side = f_score if action == 1 else 1 - f_score
                if f_side < FUNDAMENTAL_VETO:
                    continue
                conf = TECHNICAL_WEIGHT * tech + (1 - TECHNICAL_WEIGHT) * f_side
            if timeframe == "hourly" and action == 1 and fund and (fund.sentiment or 0) <= NEWS_VETO:
                continue
            strong = thresholds.get(action) is not None and tech >= thresholds[action]
            floor = (bundle or {}).get("min_moves", {}).get(action)
            if strong and floor is not None and move * action <= floor:
                strong = False
            if best is None or conf > best["conf"]:
                best = {"action": action, "conf": conf, "tech": tech, "strong": strong}
        if best is None:
            continue

        last = df.iloc[-1]
        levels = _trade_levels(best["action"], float(last["close"]), float(last["atr"]), analysis.levels)
        if levels is None:
            continue
        aligned = [p["name"] for p in analysis.patterns if p["direction"] == best["action"]]
        if not best["strong"] and not aligned:
            continue           # watchlist entries need at least one concrete supporting signal
        candidates.append({**best, "move": move, "inst": inst, "fund": fund, "f_score": f_score, "df": df,
                           "analysis": analysis, "levels": levels, "aligned": aligned})

    # Strong: every setup past the proven cut-off. Watchlist: the best of the rest, per side.
    strong = [c for c in candidates if c["strong"]]
    by_move = (bundle or {}).get("rank_by_expected_move") or {}

    def rank(c):
        if by_move.get(c["action"]) and c["move"] is not None:
            return c["move"] * c["action"]
        return c["conf"] + 0.01 * len(c["aligned"])

    watch = []
    for action in (1, -1):
        rest = sorted((c for c in candidates if not c["strong"] and c["action"] == action), key=rank, reverse=True)
        watch.extend(rest[:WATCHLIST_SIZE])

    cards = []
    for c, tier in [(c, "strong") for c in strong] + [(c, "watchlist") for c in watch]:
        action, inst, fund, df, analysis = c["action"], c["inst"], c["fund"], c["df"], c["analysis"]
        entry, stop, target, rr = c["levels"]
        stats = model.backtest_stats(bundle, action, c["tech"], c["move"]) if bundle else None
        last = df.iloc[-1]
        reasons = c["aligned"][:5] + (_fundamental_reasons(fund) if timeframe != "hourly" else [])
        if not c["aligned"]:
            reasons.insert(0, "Model pattern match across indicators (no single standout signal)")
        cards.append(database_models.market_signals(
            instrument_fk=inst.id, timeframe=timeframe, action="BUY" if action == 1 else "SHORT", tier=tier,
            confidence=round(c["conf"], 4), technical_score=round(c["tech"], 4),
            fundamental_score=round(c["f_score"], 4) if c["f_score"] is not None and timeframe != "hourly" else None,
            entry=entry, stop_loss=stop, target=target, risk_reward=rr,
            via_futures=int(action == -1 and (timeframe != "hourly" or inst.asset_type == "commodity")),
            reasons=reasons,
            technicals={**_technical_snapshot(last), "bar_time": df.index[-1].isoformat(),
                        "patterns": analysis.patterns, "levels": analysis.levels,
                        "model": "ml" if bundle else "rules",
                        "threshold": thresholds.get(action),
                        "expected_move_atr": round(c["move"], 3) if c["move"] is not None else None,
                        "rank": round(float(rank(c)), 4),
                        "min_move": (bundle or {}).get("min_moves", {}).get(action),
                        "backtest_precision": (stats or {}).get("precision"),
                        "backtest_calls": (stats or {}).get("calls"),
                        "base_rate": bundle["base_rates"][action] if bundle else None},
            fundamentals=({"score": c["f_score"], "sentiment": fund.sentiment} if fund else None),
            generated_at=now, valid_until=valid_until, is_stale=0,
        ))

    if scanned == 0:
        # Feed failure: keep the previous cards but flag them, rather than showing an empty page.
        db.query(database_models.market_signals).filter(database_models.market_signals.timeframe == timeframe).update({"is_stale": 1})
        db.commit()
        raise RuntimeError(f"No fresh {timeframe} data for any instrument; previous signals marked stale")

    db.query(database_models.market_signals).filter(database_models.market_signals.timeframe == timeframe).delete()
    db.add_all(cards)
    db.commit()
    return {"timeframe": timeframe, "scanned": scanned, "signals": len(cards),
            "strong": sum(c.tier == "strong" for c in cards), "watchlist": sum(c.tier == "watchlist" for c in cards),
            "buy": sum(c.action == "BUY" for c in cards), "short": sum(c.action == "SHORT" for c in cards),
            "skipped_stale": skipped_stale, "model": "ml" if bundle else "rules",
            "thresholds": {"buy": thresholds.get(1), "short": thresholds.get(-1)}}
