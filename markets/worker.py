"""Background worker for the markets module.

    python -m markets.worker            run on the schedule below (and pick up "Refresh" requests)
    python -m markets.worker --once     run everything now: universe, fundamentals, training, scans
    python -m markets.worker --job scan_daily   run a single job now
    python -m markets.worker --job train_hourly --force   save the new model even if the saved one is better

It runs as its own process so API workers never duplicate jobs; the API only reads results.
Schedule (IST):
    universe        Saturday 06:00
    fundamentals    daily 07:30
    scan_hourly     Mon-Fri at :20 past, 09:20-15:20 (stocks) and to 23:20 (commodities)
    scan_daily      Mon-Fri 16:15
    scan_weekly     Saturday 08:00
    evaluate_signals Mon-Fri 16:45 and Saturday 09:00: score past cards whose hold period is over
    cody_cleanup    daily 03:00: delete Cody chat logs older than 90 days (reviewed questions are kept)
    train           Sunday 06:00 (all three timeframes), then Cody's intent model (cody.train)
"""

import argparse
import datetime
import logging
import sys
import time
import traceback

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

import database_models
from database import engine, session
from markets import context, data, fundamentals, history, model, scanner, universe
from markets.config import TIMEFRAMES

log = logging.getLogger("markets.worker")
JOBS = ("universe", "fundamentals", "train_hourly", "train_daily", "train_weekly", "scan_hourly", "scan_daily", "scan_weekly",
        "evaluate_signals")


def _train(db, timeframe: str, force: bool = False) -> dict:
    instruments = db.query(database_models.market_instruments).filter(database_models.market_instruments.is_active == 1).all()
    frames = data.history(timeframe, [i.yahoo_ticker for i in instruments])
    result = model.train(frames, timeframe, context.build(timeframe, frames, instruments), force=force)
    db.add(database_models.market_model_runs(timeframe=timeframe, metrics=result["metrics"], model_path=result["path"]))
    db.commit()
    return result["metrics"]


def _dispatch(db, job: str, force: bool = False) -> dict:
    if job == "universe":
        return universe.sync_universe(db)
    if job == "fundamentals":
        return fundamentals.refresh(db)
    if job.startswith("train_"):
        return _train(db, job.removeprefix("train_"), force)
    if job.startswith("scan_"):
        return scanner.scan(db, job.removeprefix("scan_"))
    if job == "evaluate_signals":
        return history.evaluate(db)
    raise ValueError(f"Unknown job {job}")


def run_job(job: str, job_row_id: int | None = None, force: bool = False) -> dict | None:
    db = session()
    row = db.get(database_models.market_jobs, job_row_id) if job_row_id else None
    if row is None:
        row = database_models.market_jobs(job=job, status="running")
        db.add(row)
    row.status = "running"
    db.commit()
    started = time.monotonic()
    try:
        result = _dispatch(db, job, force)
        row.status, row.detail = "done", {**(row.detail or {}), "result": result, "seconds": round(time.monotonic() - started)}
        log.info("%s done in %ds: %s", job, time.monotonic() - started, result)
        return result
    except Exception as exc:
        db.rollback()
        row = db.get(database_models.market_jobs, row.id)
        row.status, row.detail = "failed", {"error": str(exc), "trace": traceback.format_exc()[-2000:]}
        log.error("%s failed: %s", job, exc)
        return None
    finally:
        row.finished_at = datetime.datetime.now(datetime.timezone.utc)
        db.commit()
        db.close()


def run_requested():
    """Runs refresh requests queued from the UI (POST /market/refresh)."""
    db = session()
    pending = db.query(database_models.market_jobs).filter(database_models.market_jobs.status == "requested") \
        .order_by(database_models.market_jobs.id).all()
    ids = [(p.job, p.id) for p in pending]
    db.close()
    for job, row_id in ids:
        run_job(job, row_id)


# Smallest first. Run one after another, never in parallel: building the training data for one
# timeframe takes most of the free memory on this machine.
TRAIN_ORDER = ("weekly", "daily", "hourly")


def train_all():
    for tf in TRAIN_ORDER:
        run_job(f"train_{tf}")
    train_cody()


def cody_cleanup():
    """Daily: Cody's 90-day chat-log retention (cody.cleanup)."""
    try:
        from cody import cleanup

        db = session()
        try:
            log.info("Cody cleanup: %s", cleanup.run(db))
        finally:
            db.close()
    except Exception:
        log.exception("Cody cleanup failed")


def train_cody():
    """Weekly retrain of Cody's intent model from reviewed questions (seconds; kept only if not worse)."""
    try:
        from cody import train as cody_train

        db = session()
        try:
            result = cody_train.run(db, "weekly")
            log.info("Cody retrain: %s", result["reason"])
        finally:
            db.close()
    except Exception:
        log.exception("Cody retrain failed")


def run_all():
    for job in ("universe", "fundamentals"):
        run_job(job)
    for tf in TIMEFRAMES:
        if not model.model_path(tf).exists():
            run_job(f"train_{tf}")
        run_job(f"scan_{tf}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run every job now and exit")
    parser.add_argument("--job", choices=JOBS, help="run one job now and exit")
    parser.add_argument("--force", action="store_true",
                        help="with --job train_*: save the new model even if the saved one has more strong rules")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    database_models.Base.metadata.create_all(bind=engine)

    if args.job:
        return 0 if run_job(args.job, force=args.force) is not None else 1
    if args.once:
        run_all()
        return 0

    ist = "Asia/Kolkata"
    sched = BlockingScheduler(timezone=ist)
    add = lambda job, **cron: sched.add_job(run_job, CronTrigger(timezone=ist, **cron), args=[job],
                                            id=job + str(cron), max_instances=1, coalesce=True, misfire_grace_time=600)
    add("universe", day_of_week="sat", hour=6, minute=0)
    add("fundamentals", hour=7, minute=30)
    add("scan_hourly", day_of_week="mon-fri", hour="9-23", minute=20)
    add("scan_daily", day_of_week="mon-fri", hour=16, minute=15)
    add("scan_weekly", day_of_week="sat", hour=8, minute=0)
    add("evaluate_signals", day_of_week="mon-fri", hour=16, minute=45)
    add("evaluate_signals", day_of_week="sat", hour=9, minute=0)
    sched.add_job(train_all, CronTrigger(timezone=ist, day_of_week="sun", hour=6, minute=0), id="train_all",
                  max_instances=1, coalesce=True, misfire_grace_time=600)
    sched.add_job(cody_cleanup, CronTrigger(timezone=ist, hour=3, minute=0), id="cody_cleanup",
                  max_instances=1, coalesce=True, misfire_grace_time=3600)
    sched.add_job(run_requested, "interval", seconds=30, id="requests", max_instances=1, coalesce=True)
    log.info("Markets worker started; Ctrl+C to stop")
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
