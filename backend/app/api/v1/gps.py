"""GPS tracking routes."""
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import select, or_, not_, exists

from app.database import get_db
from app.models import GpsPoint, Logbook
from app.schemas import GpsPointCreate, GpsPointResponse
from app.api.v1.auth import get_current_user
from app.access import require_vessel, require_logbook
from app.services.tracking_service import publish_gps_point

router = APIRouter()
MAX_NMEA_LINES = 5000


class NmeaImportRequest(BaseModel):
    vessel_id: UUID
    nmea_data: str


def _verify_nmea_checksum(sentence: str) -> bool:
    if "*" not in sentence:
        return True
    body, checksum_hex = sentence.rsplit("*", 1)
    if body.startswith(("$", "!")):
        body = body[1:]
    if len(checksum_hex) < 2:
        return False
    calc = 0
    for ch in body:
        calc ^= ord(ch)
    try:
        expected = int(checksum_hex[:2], 16)
    except ValueError:
        return False
    return calc == expected


def _parse_rmc_timestamp(time_str: str, date_str: str) -> datetime:
    if len(time_str) >= 6 and len(date_str) == 6:
        try:
            hh = int(time_str[0:2])
            mm = int(time_str[2:4])
            ss = int(float(time_str[4:]))
            dd = int(date_str[0:2])
            mo = int(date_str[2:4])
            yy = int(date_str[4:6])
            year = 2000 + yy if yy < 80 else 1900 + yy
            return datetime(year, mo, dd, hh, mm, min(ss, 59))
        except ValueError:
            pass
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_rmc(sentence: str):
    if not _verify_nmea_checksum(sentence):
        return None
    core = sentence.split("*", 1)[0]
    parts = core.split(",")
    if len(parts) < 10 or not parts[0].endswith("RMC"):
        return None
    if parts[2] != "A":  # Void position
        return None

    try:
        lat_val, lat_dir = parts[3], parts[4]
        lng_val, lng_dir = parts[5], parts[6]
        if lat_dir not in ("N", "S") or lng_dir not in ("E", "W"):
            return None

        lat_deg = float(lat_val[:2])
        lat_min = float(lat_val[2:])
        latitude = lat_deg + (lat_min / 60.0)
        if lat_dir == "S":
            latitude = -latitude

        lng_deg = float(lng_val[:3])
        lng_min = float(lng_val[3:])
        longitude = lng_deg + (lng_min / 60.0)
        if lng_dir == "W":
            longitude = -longitude

        if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
            return None

        speed = float(parts[7]) if parts[7] else 0.0
        course = float(parts[8]) if parts[8] else 0.0
        ts = _parse_rmc_timestamp(parts[1], parts[9])

        return {
            "timestamp": ts,
            "latitude": latitude,
            "longitude": longitude,
            "speed": max(0.0, speed),
            "course": course,
        }
    except Exception:
        return None


@router.post("", response_model=GpsPointResponse, status_code=201)
def add_gps_point(
    data: GpsPointCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user)
    dump = data.model_dump()
    dump["vessel_id"] = str(data.vessel_id)
    if dump["timestamp"].tzinfo is not None:
        dump["timestamp"] = dump["timestamp"].astimezone(timezone.utc).replace(tzinfo=None)
    point = GpsPoint(**dump)
    db.add(point)
    db.flush()
    publish_gps_point(point)
    return point


@router.get("/vessel/{vessel_id}", response_model=list[GpsPointResponse])
def get_gps_track(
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
    return db.execute(query).scalars().all()


@router.get("/vessel/{vessel_id}/latest", response_model=GpsPointResponse)
def get_latest_position(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user)
    point = db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == str(vessel_id))
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()
    if not point:
        raise HTTPException(status_code=404, detail="No GPS data")
    return point


@router.post("/nmea", response_model=list[GpsPointResponse], status_code=201)
def import_nmea_data(
    data: NmeaImportRequest,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user)
    lines = data.nmea_data.splitlines()
    if len(lines) > MAX_NMEA_LINES:
        raise HTTPException(status_code=413, detail=f"Too many NMEA lines (max {MAX_NMEA_LINES})")

    points = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line or "RMC" not in line:
            continue
        parsed = parse_rmc(line)
        if parsed:
            point = GpsPoint(
                vessel_id=str(data.vessel_id),
                timestamp=parsed["timestamp"],
                latitude=parsed["latitude"],
                longitude=parsed["longitude"],
                speed=parsed["speed"],
                course=parsed["course"],
                raw_nmea=line,
                source="nmea",
            )
            db.add(point)
            points.append(point)

    if not points:
        raise HTTPException(status_code=400, detail="No valid NMEA RMC sentences found or parsed")

    db.flush()
    for p in points:
        db.refresh(p)
        publish_gps_point(p)
    return points


def public_track(db, logbook_id):
    logbook = require_logbook(db, logbook_id, public=True)
    if not logbook.vessel_id or not logbook.started_at:
        raise HTTPException(409, "Public GPS requires a vessel and a voyage start time")
    end = logbook.ended_at or datetime.now(timezone.utc).replace(tzinfo=None)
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
        GpsPoint.timestamp >= logbook.started_at,
        GpsPoint.timestamp <= end,
        not_(private_overlap),
    ).order_by(GpsPoint.timestamp)).scalars().all()


@router.get("/public/logbook/{logbook_id}", response_model=list[GpsPointResponse])
def get_public_logbook_track(logbook_id: UUID, db: Session = Depends(get_db)):
    return public_track(db, logbook_id)


@router.get("/public/vessel/{vessel_id}", response_model=list[GpsPointResponse])
def get_public_gps_track(
    vessel_id: UUID, logbook_id: UUID, db: Session = Depends(get_db),
):
    """Compatibility route requires explicit voyage scope; no vessel-wide dump."""
    logbook = require_logbook(db, logbook_id, public=True)
    if logbook.vessel_id != str(vessel_id):
        raise HTTPException(403, "Vessel does not belong to this logbook")
    return public_track(db, logbook_id)


@router.delete("/{point_id}")
def delete_gps_point(
    point_id: int,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    point = db.execute(select(GpsPoint).where(GpsPoint.id == point_id)).scalar_one_or_none()
    if not point:
        raise HTTPException(status_code=404, detail="GPS point not found")
    require_vessel(db, point.vessel_id, current_user, owner_only=True)
    db.delete(point)
    db.flush()
    return {"status": "deleted"}
