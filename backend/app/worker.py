"""Dedicated Podman worker service: Garmin poller, Auto-State Machine, Marine AI & Watchdog."""
import asyncio
import logging
import signal
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.database import Base, SessionLocal, engine, ensure_schema_columns
from app.models import Logbook, Vessel, VesselTracker
from app.services.audit_service import register_audit_listeners
from app.services.tracking_service import poll_garmin_tracker, utcnow_naive
from app.services.voyage_state_machine import evaluate_vessel_automation

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("logbook.worker")

HEARTBEAT_FILE = Path("/tmp/worker_heartbeat")
LOOP_INTERVAL_SEC = 60.0


def write_heartbeat() -> None:
    try:
        tmp = HEARTBEAT_FILE.with_suffix(".tmp")
        tmp.write_text(utcnow_naive().isoformat(), encoding="utf-8")
        tmp.replace(HEARTBEAT_FILE)
    except Exception as exc:
        logger.warning("Failed to write heartbeat: %s", exc)


async def run_worker_cycle() -> None:
    now = utcnow_naive()
    # 1. Garmin inReach MapShare KML polling
    db = SessionLocal()
    try:
        trackers = db.execute(
            select(VesselTracker).where(
                VesselTracker.is_enabled.is_(True),
                VesselTracker.garmin_kml_url.is_not(None),
                VesselTracker.garmin_kml_url != "",
            )
        ).scalars().all()
        for tracker in trackers:
            interval = max(60, int(tracker.garmin_poll_interval_sec or 300))
            if tracker.last_garmin_poll_at is None or (now - tracker.last_garmin_poll_at).total_seconds() >= interval:
                try:
                    await poll_garmin_tracker(db, tracker)
                except Exception as exc:
                    db.rollback()
                    logger.warning("Garmin poll error for vessel %s: %s", tracker.vessel_id, exc)
    except Exception as exc:
        db.rollback()
        logger.warning("Worker Garmin phase error: %s", exc)
    finally:
        db.close()

    # 2. Auto-State Machine & Njoror AI entries for each active logbook (isolated txn per vessel)
    db = SessionLocal()
    try:
        logbook_ids = db.execute(
            select(Logbook.id, Logbook.vessel_id)
            .where(Logbook.status == "active", Logbook.vessel_id.is_not(None))
        ).all()
    finally:
        db.close()

    for lb_id, v_id in logbook_ids:
        db_item = SessionLocal()
        try:
            lb = db_item.get(Logbook, lb_id)
            vessel = db_item.get(Vessel, v_id)
            if lb is None or vessel is None:
                continue
            res = await evaluate_vessel_automation(db_item, vessel, lb, now_utc=now)
            db_item.commit()
            if res.get("actions"):
                logger.info("Vessel %s state=%s actions=%s", vessel.name, res["state"], res["actions"])
        except Exception as exc:
            db_item.rollback()
            logger.warning("Automation error for logbook %s: %s", lb_id, exc)
        finally:
            db_item.close()

    # 3. GPS freshness watchdog (only when Telegram is configured)
    if settings.ENABLE_TELEGRAM and settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID:
        try:
            from app.services import watchdog
            await asyncio.to_thread(watchdog.main)
        except Exception as exc:
            logger.warning("Watchdog cycle error: %s", exc)


async def main() -> None:
    register_audit_listeners()
    Base.metadata.create_all(bind=engine)
    ensure_schema_columns(engine)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info("logbook-worker started (interval=%.0fs)", LOOP_INTERVAL_SEC)
    write_heartbeat()

    while not stop_event.is_set():
        write_heartbeat()
        try:
            await run_worker_cycle()
        except Exception as exc:
            logger.exception("Unhandled worker cycle error: %s", exc)
        write_heartbeat()

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=LOOP_INTERVAL_SEC)
        except asyncio.TimeoutError:
            pass

    logger.info("logbook-worker stopped cleanly")


if __name__ == "__main__":
    asyncio.run(main())
