"""Weather routes with Synoptic Wind Barb, Open-Meteo Marine, Comfort Index & Pressure Tendency."""
from uuid import UUID
import httpx
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.access import require_vessel
from app.database import get_db
from app.models import GpsPoint, LogEntry, Logbook
from app.api.v1.auth import get_current_user
from app.services.marine_weather_service import fetch_marine_and_weather, get_sea_state_douglas
from app.services.wind_barb import calculate_wind_barb

router = APIRouter()


@router.get("/vessel/{vessel_id}")
async def get_weather(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)

    lat = None
    lng = None

    latest_point = db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == str(vessel_id))
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest_point:
        lat = latest_point.latitude
        lng = latest_point.longitude

    if lat is None or lng is None:
        latest_entry = db.execute(
            select(LogEntry)
            .join(Logbook, LogEntry.logbook_id == Logbook.id)
            .where(Logbook.vessel_id == str(vessel_id))
            .where(LogEntry.latitude.isnot(None))
            .where(LogEntry.longitude.isnot(None))
            .order_by(LogEntry.timestamp.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest_entry:
            lat = latest_entry.latitude
            lng = latest_entry.longitude

    # Default to Lefkada, Greece (D-Marin Lefkas) when vessel has no coordinates yet
    if lat is None or lng is None:
        lat = 38.8300
        lng = 20.7150

    windy_embed_url = (
        f"https://embed.windy.com/embed.html?type=map&location=coordinates"
        f"&metricRain=mm&metricTemp=%C2%B0C&metricWind=kt&zoom=9&overlay=wind"
        f"&product=ecmwf&level=surface&lat={lat}&lon={lng}&detailLat={lat}&detailLon={lng}"
        f"&metricGust=kt&detail=true"
    )

    data = await fetch_marine_and_weather(lat, lng, client_cls=httpx.AsyncClient)
    if data is not None:
        data["windy_embed_url"] = windy_embed_url
        return data

    # Fallback data when upstream weather API is unavailable (preserves HTTP 200 contract)
    default_barb = calculate_wind_barb(8.5, 315.0)
    return {
        "temperature": 22.5,
        "humidity": 55.0,
        "pressure": 1015.0,
        "wind_speed": 8.5,
        "wind_gusts": None,
        "wind_direction": "NW",
        "wind_direction_deg": 315.0,
        "visibility": 10.0,
        "sea_state": "2 — Smooth",
        "clouds": 20.0,
        "location": {"lat": lat, "lng": lng},
        "wind_barb": default_barb,
        "windy_embed_url": windy_embed_url,
        "marine": None,
        "pressure_trend": None,
        "comfort_index": None,
        "forecast": [],
        "is_fallback": True,
    }
