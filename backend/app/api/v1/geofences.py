"""Geofencing management and boundary alerts API."""
import math
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.access import require_logbook
from app.database import get_db
from app.models import GeofenceZone
from app.schemas import GeofenceZoneCreate, GeofenceZoneResponse
from app.api.v1.auth import get_current_user
from app.services.geofence_service import evaluate_active_geofences

router = APIRouter()


@router.post("/zones", response_model=GeofenceZoneResponse, status_code=201)
def create_geofence_zone(
    data: GeofenceZoneCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create a new circular or polygonal geofence zone."""
    require_logbook(db, data.logbook_id, current_user)

    has_circle = any(v is not None for v in (data.latitude, data.longitude, data.radius))
    has_polygon = data.polygon_coordinates is not None

    if has_circle and has_polygon:
        raise HTTPException(
            status_code=400,
            detail="Specify either circular parameters or polygon_coordinates, not both.",
        )

    if not has_polygon:
        if data.latitude is None or data.longitude is None or data.radius is None:
            raise HTTPException(
                status_code=400,
                detail="Circular zones require latitude, longitude, and radius parameters.",
            )
        if data.radius <= 0:
            raise HTTPException(status_code=400, detail="Circle radius must be positive.")
    else:
        if len(data.polygon_coordinates) < 3:
            raise HTTPException(
                status_code=400,
                detail="Polygonal zones require at least 3 coordinates.",
            )
        for pt in data.polygon_coordinates:
            if (
                not isinstance(pt, list)
                or len(pt) != 2
                or not all(isinstance(c, (int, float)) and math.isfinite(c) for c in pt)
                or not (-90.0 <= pt[0] <= 90.0 and -180.0 <= pt[1] <= 180.0)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Each polygon coordinate must be a valid [latitude, longitude] pair.",
                )

    zone = GeofenceZone(
        id=str(uuid4()),
        logbook_id=str(data.logbook_id),
        name=data.name,
        zone_type=data.zone_type,
        latitude=data.latitude,
        longitude=data.longitude,
        radius=data.radius,
        polygon_coordinates=data.polygon_coordinates,
        is_active=data.is_active if data.is_active is not None else True,
    )
    db.add(zone)
    db.flush()
    db.refresh(zone)
    return zone


@router.get("/zones/{logbook_id}", response_model=list[GeofenceZoneResponse])
def list_geofence_zones(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_logbook(db, logbook_id, current_user)
    return db.execute(
        select(GeofenceZone)
        .where(GeofenceZone.logbook_id == str(logbook_id))
        .order_by(GeofenceZone.created_at.desc())
    ).scalars().all()


@router.delete("/zones/{zone_id}")
def delete_geofence_zone(
    zone_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = db.execute(select(GeofenceZone).where(GeofenceZone.id == str(zone_id))).scalar_one_or_none()
    if not zone:
        raise HTTPException(status_code=404, detail="Geofence zone not found")
    require_logbook(db, zone.logbook_id, current_user)
    db.delete(zone)
    db.flush()
    return {"status": "deleted"}


@router.post("/zones/{zone_id}/toggle", response_model=GeofenceZoneResponse)
def toggle_geofence_zone(
    zone_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = db.execute(select(GeofenceZone).where(GeofenceZone.id == str(zone_id))).scalar_one_or_none()
    if not zone:
        raise HTTPException(status_code=404, detail="Geofence zone not found")
    require_logbook(db, zone.logbook_id, current_user)
    zone.is_active = not zone.is_active
    db.flush()
    db.refresh(zone)
    return zone


@router.get("/verify-position/{logbook_id}")
def verify_position(
    logbook_id: UUID,
    lat: float,
    lng: float,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    require_logbook(db, logbook_id, current_user)
    alerts = evaluate_active_geofences(str(logbook_id), lat, lng, db)
    return {"alerts": alerts}
