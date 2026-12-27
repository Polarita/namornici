"""Automated Logbook Generator Service (multi-logbook safe, no ORM mutation)."""
import asyncio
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
from app.models import GpsPoint, Logbook, LogEntry, Vessel
from app.services.ai_service import generate_hourly_log_entry
from app.services.audit_service import register_audit_listeners
from app.services.units import format_coords
from app.services.wind_barb import calculate_wind_barb, get_cardinal_direction

logger = logging.getLogger(__name__)
_PRAGUE_TZ = ZoneInfo("Europe/Prague")
register_audit_listeners()


def calculate_distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 3440.065  # Earth radius in nautical miles
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(((lon2 - lon1 + 180.0) % 360.0) - 180.0)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2.0) ** 2
    )
    a = min(1.0, max(0.0, a))
    return R * 2.0 * math.asin(math.sqrt(a))


def calculate_average_speed(gps_points) -> float:
    """Compute time-weighted average speed (kn) without mutating ORM objects."""
    if not gps_points:
        return 0.0
    points = sorted(gps_points, key=lambda x: x.timestamp)
    computed = []
    for i, p in enumerate(points):
        if p.speed is not None:
            computed.append(float(p.speed))
        elif i > 0:
            prev = points[i - 1]
            dt = (p.timestamp - prev.timestamp).total_seconds()
            if dt > 10:
                dist = calculate_distance_nm(prev.latitude, prev.longitude, p.latitude, p.longitude)
                computed.append(dist / (dt / 3600.0))
            else:
                computed.append(0.0)
        else:
            computed.append(0.0)

    # Walk backwards to isolate the latest moving segment (>= 0.5 kn)
    start_idx = len(computed)
    for i in range(len(computed) - 1, -1, -1):
        if computed[i] < 0.5:
            break
        start_idx = i

    if start_idx >= len(computed):
        return 0.0

    # Time-weighted average across moving segment when timestamps allow
    total_dist = 0.0
    total_hours = 0.0
    for i in range(max(1, start_idx), len(points)):
        dt_h = (points[i].timestamp - points[i - 1].timestamp).total_seconds() / 3600.0
        if dt_h > 0:
            total_dist += calculate_distance_nm(
                points[i - 1].latitude, points[i - 1].longitude,
                points[i].latitude, points[i].longitude,
            )
            total_hours += dt_h
    if total_hours > 0:
        return total_dist / total_hours
    seg = computed[start_idx:]
    return sum(seg) / len(seg) if seg else 0.0


def get_sea_state_douglas(wind_speed_knots: float) -> str:
    if wind_speed_knots < 3:
        return "0 — Calm (glassy)"
    if wind_speed_knots < 7:
        return "1 — Calm (rippled)"
    if wind_speed_knots < 11:
        return "2 — Smooth"
    if wind_speed_knots < 17:
        return "3 — Slight"
    if wind_speed_knots < 22:
        return "4 — Moderate"
    if wind_speed_knots < 28:
        return "5 — Rough"
    return "6 — Very rough"


async def fetch_weather(lat: float, lng: float) -> dict:
    """Fetch live weather; returns None fields (never fabricated data) on outage."""
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lng}"
            f"&current=temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,wind_direction_10m,cloud_cover"
        )
        async with httpx.AsyncClient() as client:
            res = await client.get(url, timeout=10.0)
            if res.status_code == 200:
                current = res.json().get("current") or {}
                w_kmh = current.get("wind_speed_10m")
                w_kn = (float(w_kmh) / 1.852) if w_kmh is not None else None
                w_deg = float(current["wind_direction_10m"]) % 360.0 if current.get("wind_direction_10m") is not None else None
                return {
                    "temperature": current.get("temperature_2m"),
                    "pressure": current.get("surface_pressure"),
                    "wind_speed": round(w_kn, 1) if w_kn is not None else None,
                    "wind_direction": get_cardinal_direction(w_deg) if w_deg is not None else None,
                    "wind_direction_deg": w_deg,
                    "sea_state": get_sea_state_douglas(w_kn) if w_kn is not None else None,
                    "clouds": current.get("cloud_cover"),
                    "wind_barb": calculate_wind_barb(w_kn, w_deg) if (w_kn is not None and w_deg is not None) else {},
                }
    except Exception as e:
        logger.warning("Weather API error: %s", e)
    return {
        "temperature": None,
        "pressure": None,
        "wind_speed": None,
        "wind_direction": None,
        "wind_direction_deg": None,
        "sea_state": None,
        "clouds": None,
        "wind_barb": {},
    }


_MARINE_KEYS = ("marina", "harbour", "port", "bay", "sea")
_INLAND_KEYS = (
    "attraction", "historic", "museum", "castle", "peak", "viewpoint",
    "restaurant", "cafe", "bar", "tourism", "amenity",
    "road", "pedestrian", "footway", "village", "town", "city", "suburb", "island",
)


async def get_location_details(lat: float, lng: float) -> dict:
    url = f"https://nominatim.openstreetmap.org/reverse?lat={lat}&lon={lng}&format=json&accept-language=cs,en&zoom=16"
    headers = {"User-Agent": "NamorniciLogbookAutoGenerator/1.0 (+https://denik.namornici.online)"}
    try:
        async with httpx.AsyncClient() as client:
            res = await client.get(url, headers=headers, timeout=10.0)
            if res.status_code == 200:
                data = res.json()
                address = data.get("address") or {}
                locality = (
                    address.get("village")
                    or address.get("town")
                    or address.get("city")
                    or address.get("island")
                    or address.get("suburb")
                    or ""
                )
                for key in _MARINE_KEYS:
                    if key in address:
                        return {
                            "display_name": data.get("display_name", ""),
                            "place_name": address[key],
                            "place_type": key,
                            "is_inland_place": False,
                            "locality": locality,
                        }
                for key in _INLAND_KEYS:
                    if key in address:
                        return {
                            "display_name": data.get("display_name", ""),
                            "place_name": address[key],
                            "place_type": key,
                            "is_inland_place": True,
                            "locality": locality,
                        }
                return {
                    "display_name": data.get("display_name", "otevřené moře"),
                    "place_name": "",
                    "place_type": "open_sea",
                    "is_inland_place": False,
                    "locality": locality,
                }
    except Exception as e:
        logger.warning("Nominatim geocoding error: %s", e)
    return {"display_name": "otevřené moře", "place_name": "", "place_type": "open_sea"}


async def process_logbook(db, logbook: Logbook):
    vessel = db.execute(select(Vessel).where(Vessel.id == logbook.vessel_id)).scalar_one_or_none()
    if not vessel:
        return
    gps_points = db.execute(
        select(GpsPoint).where(GpsPoint.vessel_id == vessel.id).order_by(GpsPoint.timestamp.desc()).limit(100)
    ).scalars().all()
    if not gps_points:
        return

    latest_gps = gps_points[0]
    lat, lng = latest_gps.latitude, latest_gps.longitude
    avg_speed = calculate_average_speed(gps_points)
    weather = await fetch_weather(lat, lng)
    location_info = await get_location_details(lat, lng)

    last_entries = db.execute(
        select(LogEntry).where(LogEntry.logbook_id == logbook.id).order_by(LogEntry.timestamp.desc()).limit(2)
    ).scalars().all()

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    local_time_str = now_utc.replace(tzinfo=timezone.utc).astimezone(_PRAGUE_TZ).strftime("%d. %m. %Y %H:%M %Z")
    narrative = await generate_hourly_log_entry(
        vessel_name=vessel.name,
        current_time_str=local_time_str,
        lat=lat,
        lng=lng,
        location_info=location_info,
        avg_speed=avg_speed,
        weather=weather,
        last_entries=last_entries,
    )

    category = "anchor" if (location_info["place_type"] in ("marina", "harbour", "port") or avg_speed < 0.5) else "navigation"
    db.add(LogEntry(
        logbook_id=logbook.id,
        timestamp=now_utc,
        latitude=lat,
        longitude=lng,
        course=latest_gps.course,
        speed=round(avg_speed, 2),
        wind_direction=weather["wind_direction_deg"],
        wind_speed=weather["wind_speed"],
        pressure=weather["pressure"],
        temperature=weather["temperature"],
        sea_state=weather["sea_state"],
        notes=narrative,
        category=category,
        created_at=now_utc,
    ))
    db.commit()
    logger.info("Created auto entry for %s at %s", vessel.name, format_coords(lat, lng, 5))


async def main():
    db = SessionLocal()
    try:
        logbooks = db.execute(select(Logbook).where(Logbook.status == "active")).scalars().all()
        for lb in logbooks:
            try:
                await process_logbook(db, lb)
            except Exception as e:
                db.rollback()
                logger.exception("Auto logbook failed for %s: %s", lb.id, e)
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
