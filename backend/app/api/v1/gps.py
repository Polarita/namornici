"""GPS tracking routes."""
from uuid import UUID
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select, and_, or_, not_, exists

from app.database import get_db
from app.models import GpsPoint, Logbook
from app.schemas import GpsPointCreate, GpsPointResponse
from app.api.v1.auth import get_current_user
from app.access import require_vessel, require_logbook

router = APIRouter()


@router.post("", response_model=GpsPointResponse, status_code=201)
async def add_gps_point(
    data: GpsPointCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user)
    dump = data.model_dump()
    dump["vessel_id"] = str(data.vessel_id)
    point = GpsPoint(**dump)
    db.add(point)
    db.flush()
    return point


@router.get("/vessel/{vessel_id}", response_model=list[GpsPointResponse])
async def get_gps_track(
    vessel_id: UUID,
    start: datetime = None,
    end: datetime = None,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user)
    query = select(GpsPoint).where(GpsPoint.vessel_id == str(vessel_id))
    if start:
        query = query.where(GpsPoint.timestamp >= start)
    if end:
        query = query.where(GpsPoint.timestamp <= end)
    query = query.order_by(GpsPoint.timestamp)
    result = db.execute(query)
    return result.scalars().all()


@router.get("/vessel/{vessel_id}/latest", response_model=GpsPointResponse)
async def get_latest_position(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user)
    result = db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == str(vessel_id))
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    )
    point = result.scalar_one_or_none()
    if not point:
        raise HTTPException(status_code=404, detail="No GPS data")
    return point


from pydantic import BaseModel

class NmeaImportRequest(BaseModel):
    vessel_id: UUID
    nmea_data: str


def parse_rmc(sentence: str):
    parts = sentence.split(',')
    if len(parts) < 10 or not parts[0].endswith('RMC'):
        return None
    if parts[2] != 'A':  # Void position
        return None
    
    try:
        # Latitude
        lat_val = parts[3]
        lat_dir = parts[4]
        lat_deg = float(lat_val[:2])
        lat_min = float(lat_val[2:])
        latitude = lat_deg + (lat_min / 60.0)
        if lat_dir == 'S':
            latitude = -latitude
            
        # Longitude
        lng_val = parts[5]
        lng_dir = parts[6]
        lng_deg = float(lng_val[:3])
        lng_min = float(lng_val[3:])
        longitude = lng_deg + (lng_min / 60.0)
        if lng_dir == 'W':
            longitude = -longitude
            
        # Speed & Course
        speed = float(parts[7]) if parts[7] else 0.0
        course = float(parts[8]) if parts[8] else 0.0
        
        return {
            "latitude": latitude,
            "longitude": longitude,
            "speed": speed,
            "course": course
        }
    except Exception:
        return None


@router.post("/nmea", response_model=list[GpsPointResponse], status_code=201)
async def import_nmea_data(
    data: NmeaImportRequest,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user)
    points = []
    for line in data.nmea_data.split('\n'):
        line = line.strip()
        if not line:
            continue
        try:
            parsed = None
            if 'RMC' in line:
                parsed = parse_rmc(line)
            
            if parsed:
                point = GpsPoint(
                    vessel_id=str(data.vessel_id),
                    timestamp=datetime.utcnow(),
                    latitude=parsed["latitude"],
                    longitude=parsed["longitude"],
                    speed=parsed["speed"],
                    course=parsed["course"],
                    raw_nmea=line,
                    source="nmea"
                )
                db.add(point)
                points.append(point)
        except Exception:
            continue
            
    if not points:
        raise HTTPException(status_code=400, detail="No valid NMEA RMC sentences found or parsed")
        
    db.commit()
    # Ensure they have IDs assigned
    for p in points:
        db.refresh(p)
    return points


def public_track(db, logbook_id):
    logbook = require_logbook(db, logbook_id, public=True)
    if not logbook.vessel_id or not logbook.started_at:
        raise HTTPException(409, "Public GPS requires a vessel and a voyage start time")
    end = logbook.ended_at or datetime.utcnow()
    # GPS points have no logbook_id. Never expose points covered by a private
    # voyage on the same vessel, including ambiguous undated private voyages.
    private_overlap = exists(select(Logbook.id).where(
        Logbook.vessel_id == logbook.vessel_id,
        or_(Logbook.is_public.is_(False), Logbook.is_public.is_(None)),
        or_(Logbook.started_at.is_(None), Logbook.started_at <= GpsPoint.timestamp),
        or_(Logbook.ended_at.is_(None), Logbook.ended_at >= GpsPoint.timestamp),
    ))
    return db.execute(select(GpsPoint).where(
        GpsPoint.vessel_id == logbook.vessel_id,
        GpsPoint.timestamp >= logbook.started_at, GpsPoint.timestamp <= end,
        not_(private_overlap),
    ).order_by(GpsPoint.timestamp)).scalars().all()


@router.get("/public/logbook/{logbook_id}", response_model=list[GpsPointResponse])
async def get_public_logbook_track(logbook_id: UUID, db: Session = Depends(get_db)):
    return public_track(db, logbook_id)


@router.get("/public/vessel/{vessel_id}", response_model=list[GpsPointResponse])
async def get_public_gps_track(
    vessel_id: UUID, logbook_id: UUID, db: Session = Depends(get_db),
):
    """Compatibility route requires explicit voyage scope; no vessel-wide dump."""
    logbook = require_logbook(db, logbook_id, public=True)
    if logbook.vessel_id != str(vessel_id):
        raise HTTPException(403, "Vessel does not belong to this logbook")
    return public_track(db, logbook_id)


@router.delete("/{point_id}")
async def delete_gps_point(
    point_id: int,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.models import Vessel
    result = db.execute(select(GpsPoint).where(GpsPoint.id == point_id))
    point = result.scalar_one_or_none()
    if not point:
        raise HTTPException(status_code=404, detail="GPS point not found")
        
    vessel_result = db.execute(select(Vessel).where(Vessel.id == point.vessel_id))
    vessel = vessel_result.scalar_one_or_none()
    if not vessel or vessel.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized to delete this point")
        
    db.delete(point)
    db.commit()
    return {"status": "deleted"}

