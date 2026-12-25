"""AIS target management and collision warning API."""
from datetime import datetime, timezone
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.access import require_logbook
from app.database import get_db
from app.models import AisTarget, GpsPoint
from app.schemas import AisTargetCreate, AisTargetResponse
from app.api.v1.auth import get_current_user
from app.services.collision_service import calculate_cpa_tcpa

router = APIRouter()
MAX_GPS_AGE_SECONDS = 1800  # 30 minutes


@router.post("/targets", response_model=AisTargetResponse, status_code=201)
def report_ais_target(
    data: AisTargetCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Report a new AIS target detected by the client and compute CPA/TCPA."""
    logbook = require_logbook(db, data.logbook_id, current_user)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    latest_gps = db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == logbook.vessel_id)
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()

    cpa = None
    tcpa = None
    is_danger = False

    if latest_gps and latest_gps.timestamp:
        gps_ts = latest_gps.timestamp
        if gps_ts.tzinfo is not None:
            gps_ts = gps_ts.astimezone(timezone.utc).replace(tzinfo=None)
        if abs((now_utc - gps_ts).total_seconds()) <= MAX_GPS_AGE_SECONDS:
            cpa, tcpa = calculate_cpa_tcpa(
                lat1=latest_gps.latitude,
                lng1=latest_gps.longitude,
                speed1=latest_gps.speed or 0.0,
                course1=latest_gps.course or 0.0,
                lat2=data.latitude,
                lng2=data.longitude,
                speed2=data.speed or 0.0,
                course2=data.course or 0.0,
            )
            # Only trigger collision warning when vessels are actually converging within thresholds
            if cpa is not None and cpa < 1.0 and tcpa is not None and 0.0 <= tcpa <= 20.0:
                is_danger = True

    ais_target = AisTarget(
        id=str(uuid4()),
        logbook_id=str(data.logbook_id),
        mmsi=data.mmsi,
        name=data.name,
        call_sign=data.call_sign,
        ship_type=data.ship_type,
        latitude=data.latitude,
        longitude=data.longitude,
        speed=data.speed,
        course=data.course,
        heading=data.heading,
        cpa=cpa,
        tcpa=tcpa,
        is_danger=is_danger,
        timestamp=now_utc,
    )
    db.add(ais_target)
    db.flush()
    return ais_target


@router.get("/targets/{logbook_id}", response_model=list[AisTargetResponse])
def get_ais_targets(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get all AIS targets recorded for a given logbook."""
    require_logbook(db, logbook_id, current_user)
    return db.execute(
        select(AisTarget)
        .where(AisTarget.logbook_id == str(logbook_id))
        .order_by(AisTarget.timestamp.desc())
    ).scalars().all()
