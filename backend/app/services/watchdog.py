#!/usr/bin/env python3
"""Watchdog service to monitor GPS tracking freshness for all active logbooks."""
import json
import logging
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.database import SessionLocal
from app.models import Logbook, Vessel, GpsPoint
from app.config import settings
from app.services.units import format_coords

logger = logging.getLogger(__name__)
_PRAGUE_TZ = ZoneInfo("Europe/Prague")
STATE_FILE = Path(settings.STORAGE_PATH) / "watchdog_state.json"


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 3440.065
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(((lon2 - lon1 + 180.0) % 360.0) - 180.0)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2.0) ** 2
    )
    a = min(1.0, max(0.0, a))
    return R * 2.0 * math.asin(math.sqrt(a))


def send_telegram_alert(message: str) -> bool:
    token = settings.TELEGRAM_BOT_TOKEN
    chat_id = settings.TELEGRAM_CHAT_ID
    if not token or not chat_id:
        return False
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        res = httpx.post(url, json={"chat_id": chat_id, "text": message[:4000]}, timeout=10.0)
        return res.status_code == 200
    except Exception as e:
        logger.warning("Failed to send Telegram alert: %s", e)
        return False


def _load_state() -> dict:
    try:
        if STATE_FILE.exists():
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning("Could not read watchdog state: %s", e)
    return {}


def _save_state(state: dict):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    except Exception as e:
        logger.warning("Could not persist watchdog state: %s", e)


def main():
    db = SessionLocal()
    state = _load_state()
    changed = False
    try:
        logbooks = db.execute(select(Logbook).where(Logbook.status == "active")).scalars().all()
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

        for logbook in logbooks:
            if not logbook.vessel_id:
                continue
            vessel = db.execute(select(Vessel).where(Vessel.id == logbook.vessel_id)).scalar_one_or_none()
            if not vessel:
                continue
            gps_points = db.execute(
                select(GpsPoint).where(GpsPoint.vessel_id == vessel.id).order_by(GpsPoint.timestamp.desc()).limit(2)
            ).scalars().all()
            if not gps_points:
                continue

            latest = gps_points[0]
            age_sec = (now_utc - latest.timestamp).total_seconds()
            if age_sec <= 1800:
                continue

            last_speed = 0.0
            if latest.speed is not None:
                last_speed = float(latest.speed)
            elif len(gps_points) == 2:
                pt1, pt2 = gps_points[1], gps_points[0]
                dt_h = (pt2.timestamp - pt1.timestamp).total_seconds() / 3600.0
                if dt_h > 0:
                    last_speed = haversine_distance(pt1.latitude, pt1.longitude, pt2.latitude, pt2.longitude) / dt_h

            if last_speed <= 0.8:
                continue

            key = str(logbook.id)
            last_alert_str = state.get(key)
            if last_alert_str:
                try:
                    last_alert_dt = datetime.fromisoformat(last_alert_str)
                    if (now_utc - last_alert_dt).total_seconds() < 3600:
                        continue
                except ValueError:
                    pass

            local_str = latest.timestamp.replace(tzinfo=timezone.utc).astimezone(_PRAGUE_TZ).strftime("%d.%m.%Y %H:%M %Z")
            msg = (
                f"VAROVÁNÍ STRÁŽCE POLOHY (WATCHDOG)\n"
                f"Poloha plavidla {vessel.name} nebyla aktualizována více než 30 minut!\n"
                f"Poslední poloha: {format_coords(latest.latitude, latest.longitude, 5)}\n"
                f"Čas posledního bodu: {local_str}\n"
                f"Poslední rychlost: {last_speed:.1f} kn"
            )
            if send_telegram_alert(msg):
                state[key] = now_utc.isoformat()
                changed = True
    finally:
        if changed:
            _save_state(state)
        db.close()


if __name__ == "__main__":
    main()
