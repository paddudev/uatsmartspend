"""Scores every active instrument for one timeframe and replaces that timeframe's cards.

For each side (BUY, SHORT) a card needs a trade setup: a stop and a target clearing
risk:reward MIN_RISK_REWARD (markets.trades.trade_levels, the same levels training labels).
The side's model gives P(win), the chance the target is hit before the stop within the
timeframe's hold; the regressor (where training kept it) gives the expected R per trade.

Confidence shown on the card:
  hourly        P(win); fresh strongly negative news vetoes a BUY
  daily/weekly  TECHNICAL_WEIGHT x P(win) + (1 - TECHNICAL_WEIGHT) x fundamental, and a
                fundamental score strongly against the trade (< FUNDAMENTAL_VETO) vetoes it

Tiers:
  strong     P(win) reached the side's back-tested cut-off (and, with the regressor, the
             expected R cleared its floor): calls like it won >= STRONG_MIN_WIN_RATE with a
             positive average R
  watchlist  the WATCHLIST_SIZE best remaining setups per side where the model leans to a win
             (P(win) >= WATCH_MIN_PROB, expected R > 0 if the regressor is used, and at least one
             supporting pattern), shown as research ideas with no proven edge

Short selling in the Indian cash market is intraday-only for retail traders, so a daily or
weekly SHORT is offered only where futures exist (F&O stocks and commodities) and is
labelled "via futures".
"""

import datetime
import logging

import numpy as np
from sqlalchemy.orm import Session

import database_models
from markets import context, data, history, indicators, model, trades
from markets.config import MIN_CONFIDENCE, TECHNICAL_WEIGHT, TIMEFRAMES
from markets.features import features_at

log = logging.getLogger(__name__)
NEWS_VETO = -0.4
FUNDAMENTAL_VETO = 0.3
WATCHLIST_SIZE = 10      # per side, per timeframe
WATCH_MIN_PROB = 0.5     # balanced classes: above 0.5 the model leans towards a win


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
    funds = {f.instrument_fk: f for f in db.query(database_models.market_fundamentals).all()}
    now = datetime.datetime.now(datetime.timezone.utc)
    valid_until = now + datetime.timedelta(hours=cfg["valid_hours"])
    stale_cutoff = now - datetime.timedelta(hours=cfg["valid_hours"] * 3 if timeframe != "weekly" else 24 * 14)

    def side_cfg(action):
        return bundle["sides"][action] if bundle else {"threshold": MIN_CONFIDENCE, "min_r": None}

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
        rules = None if bundle else model.rule_probabilities(analysis)
        last = df.iloc[-1]
        scanned += 1

        fund = funds.get(inst.id)
        f_score = fund.score if fund and fund.score is not None else None
        best = None
        for action in (1, -1):
            if action == -1 and timeframe != "hourly" and not inst.is_fno:
                continue
            levels = trades.trade_levels(action, float(last["close"]), float(last["atr"]), analysis.levels)
            if levels is None:
                continue       # no stop/target with enough reward: no trade on this side
            tech = model.win_probability(bundle, action, feats) if bundle else rules[action]
            exp_r = model.expected_r(bundle, action, feats)
            sc = side_cfg(action)
            strong = (sc["threshold"] is not None and tech >= sc["threshold"]
                      and (sc.get("min_r") is None or (exp_r is not None and exp_r > sc["min_r"])))
            if not strong and (tech < WATCH_MIN_PROB or (exp_r is not None and exp_r <= 0)):
                continue       # the models don't lean towards this trade winning
            conf = tech
            if timeframe != "hourly" and f_score is not None:
                f_side = f_score if action == 1 else 1 - f_score
                if f_side < FUNDAMENTAL_VETO:
                    continue
                conf = TECHNICAL_WEIGHT * tech + (1 - TECHNICAL_WEIGHT) * f_side
            if timeframe == "hourly" and action == 1 and fund and (fund.sentiment or 0) <= NEWS_VETO:
                continue
            aligned = [p["name"] for p in analysis.patterns if p["direction"] == action]
            if not strong and not aligned:
                continue       # watchlist entries need at least one concrete supporting signal
            option = {"action": action, "conf": conf, "tech": tech, "strong": strong, "exp_r": exp_r,
                      "levels": levels, "aligned": aligned}
            if best is None or (option["strong"], option["conf"]) > (best["strong"], best["conf"]):
                best = option
        if best is None:
            continue
        candidates.append({**best, "inst": inst, "fund": fund, "f_score": f_score, "df": df, "analysis": analysis})

    # Strong: every setup past the proven cut-off. Watchlist: the best of the rest, per side.
    strong = [c for c in candidates if c["strong"]]

    def rank(c):
        if bundle and bundle["sides"][c["action"]].get("rank_by_expected_r") and c["exp_r"] is not None:
            return c["exp_r"]
        return c["conf"] + 0.01 * len(c["aligned"])

    strong.sort(key=rank, reverse=True)
    watch = []
    for action in (1, -1):
        rest = sorted((c for c in candidates if not c["strong"] and c["action"] == action), key=rank, reverse=True)
        watch.extend(rest[:WATCHLIST_SIZE])

    cards = []
    for c, tier in [(c, "strong") for c in strong] + [(c, "watchlist") for c in watch]:
        action, inst, fund, df, analysis = c["action"], c["inst"], c["fund"], c["df"], c["analysis"]
        entry, stop, target, rr = c["levels"]
        stats = model.backtest_stats(bundle, action, c["tech"], c["exp_r"]) if bundle else None
        sc = side_cfg(action)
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
                        "threshold": sc["threshold"], "min_r": sc.get("min_r"),
                        "expected_r": round(c["exp_r"], 3) if c["exp_r"] is not None else None,
                        "rank": round(float(rank(c)), 4),
                        "hold_bars": cfg["hold"],
                        "backtest_win_rate": (stats or {}).get("win_rate"),
                        "backtest_avg_r": (stats or {}).get("avg_r"),
                        "backtest_calls": (stats or {}).get("calls"),
                        "backtest_days_to_win": (stats or {}).get("days_to_win"),
                        "base_win_rate": sc.get("base_win_rate")},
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
    try:
        recorded = history.record(db, cards)     # kept after the next scan replaces them, then scored
    except Exception:
        log.exception("Could not record %s signals in the history", timeframe)
        db.rollback()
        recorded = None
    return {"timeframe": timeframe, "scanned": scanned, "signals": len(cards),
            "strong": sum(c.tier == "strong" for c in cards), "watchlist": sum(c.tier == "watchlist" for c in cards),
            "buy": sum(c.action == "BUY" for c in cards), "short": sum(c.action == "SHORT" for c in cards),
            "skipped_stale": skipped_stale, "model": "ml" if bundle else "rules", "history_added": recorded,
            "thresholds": {"buy": side_cfg(1)["threshold"], "short": side_cfg(-1)["threshold"]}}
