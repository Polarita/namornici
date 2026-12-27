"""AIS target management, live fleet radar, and collision warning API."""
from datetime import timedelta
import math
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.access import require_logbook, require_vessel
from app.api.v1.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import AisTarget, Logbook
from app.schemas import (
    AisLiveFeedResponse,
    AisLiveVesselResponse,
    AisOwnPosition,
    AisTargetCreate,
    AisTargetResponse,
)
from app.services.ais_service import (
    compute_target_risk,
    fetch_external_ais_targets,
    get_active_or_latest_logbook_id,
    get_own_vessel_position,
    get_portal_fleet_targets,
    upsert_ais_target,
)
from app.services.tracking_service import utcnow_naive

router = APIRouter()


@router.post("/targets", response_model=AisTargetResponse, status_code=201)
def report_ais_target(
    data: AisTargetCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Report/upsert an AIS target detected by the client and compute CPA/TCPA."""
    logbook = require_logbook(db, data.logbook_id, current_user)
    target = upsert_ais_target(
        db,
        vessel_id=str(logbook.vessel_id),
        logbook_id=str(logbook.id),
        target=data.model_dump(exclude={"logbook_id"}),
        source="ais",
        publish_sse=True,
    )
    return target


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


@router.delete("/targets/{target_id}")
def delete_ais_target(
    target_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete an AIS target owned by the current user."""
    target = db.get(AisTarget, str(target_id))
    if target is None:
        raise HTTPException(status_code=404, detail="AIS target not found")
    if target.vessel_id:
        require_vessel(db, target.vessel_id, current_user)
    elif target.logbook_id:
        require_logbook(db, target.logbook_id, current_user)
    else:
        raise HTTPException(status_code=403, detail="Not authorized to delete this AIS target")
    db.delete(target)
    db.flush()
    return {"status": "deleted", "id": str(target_id)}


@router.get("/live/{vessel_id}", response_model=AisLiveFeedResponse)
async def get_live_ais_feed(
    vessel_id: UUID,
    min_lat: Optional[float] = Query(None, ge=-90.0, le=90.0),
    min_lon: Optional[float] = Query(None, ge=-180.0, le=180.0),
    max_lat: Optional[float] = Query(None, ge=-90.0, le=90.0),
    max_lon: Optional[float] = Query(None, ge=-180.0, le=180.0),
    include_external: bool = Query(True),
    max_age_minutes: int = Query(30, ge=1, le=1440),
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Combined live radar feed: onboard AIS targets + Polarita fleet + external live AIS."""
    vessel = require_vessel(db, vessel_id, current_user)
    vid = str(vessel.id)
    now_utc = utcnow_naive()

    own_pos = get_own_vessel_position(db, vid)
    own_pos_for_risk = get_own_vessel_position(db, vid, max_age_seconds=max_age_minutes * 60) or own_pos

    # 1. Onboard AIS targets (last max_age_minutes)
    cutoff = now_utc - timedelta(minutes=max_age_minutes)
    latest_lb_id = get_active_or_latest_logbook_id(db, vid)
    filters = [AisTarget.vessel_id == vid]
    if latest_lb_id:
        filters.append(AisTarget.logbook_id == latest_lb_id)

    db_targets = db.execute(
        select(AisTarget)
        .where(or_(*filters), AisTarget.timestamp >= cutoff)
        .order_by(AisTarget.timestamp.desc())
        .limit(int(settings.AIS_MAX_TARGETS))
    ).scalars().all()

    ais_targets: list[AisLiveVesselResponse] = []
    seen_mmsi: set[str] = set()
    for t in db_targets:
        if t.mmsi in seen_mmsi:
            continue
        seen_mmsi.add(t.mmsi)
        dist_nm, cpa, tcpa, is_danger = compute_target_risk(
            own_pos_for_risk, t.latitude, t.longitude, t.speed, t.course
        )
        ais_targets.append(AisLiveVesselResponse(
            id=str(t.id),
            source=t.source or "ais",
            mmsi=t.mmsi,
            name=t.name,
            call_sign=t.call_sign,
            ship_type=t.ship_type,
            latitude=float(t.latitude),
            longitude=float(t.longitude),
            speed=float(t.speed) if t.speed is not None else None,
            course=float(t.course) if t.course is not None else None,
            heading=float(t.heading) if t.heading is not None else None,
            distance_nm=dist_nm,
            cpa=cpa,
            tcpa=tcpa,
            is_danger=is_danger,
            timestamp=t.timestamp,
            vessel_id=vid,
        ))

    # 2. Polarita Fleet (other public active voyages + user's own other active vessels)
    fleet_raw = get_portal_fleet_targets(
        db, current_vessel_id=vid, current_user=current_user, own_pos=own_pos_for_risk
    )
    fleet_targets = [AisLiveVesselResponse(**item) for item in fleet_raw]

    # 3. External live AIS (Open Waters AIS / AISHub)
    provider = (settings.AIS_PROVIDER or "none").strip().lower()
    external_enabled = bool(provider != "none" and (provider != "aishub" or settings.AIS_API_KEY))
    external_targets: list[AisLiveVesselResponse] = []
    attribution: list[str] = []

    if include_external and external_enabled:
        bbox: Optional[tuple[float, float, float, float]] = None
        if None not in (min_lat, min_lon, max_lat, max_lon):
            bbox = (float(min_lat), float(min_lon), float(max_lat), float(max_lon))
        elif own_pos is not None:
            r_nm = max(5.0, float(settings.AIS_DEFAULT_RADIUS_NM))
            dlat = r_nm / 60.0
            cos_lat = max(0.15, math.cos(math.radians(own_pos["latitude"])))
            dlon = r_nm / (60.0 * cos_lat)
            bbox = (
                own_pos["latitude"] - dlat,
                own_pos["longitude"] - dlon,
                own_pos["latitude"] + dlat,
                own_pos["longitude"] + dlon,
            )

        if bbox is not None:
            ext_raw, attribution = await fetch_external_ais_targets(
                min_lat=bbox[0],
                min_lon=bbox[1],
                max_lat=bbox[2],
                max_lon=bbox[3],
                own_pos=own_pos_for_risk,
                own_mmsi=vessel.mmsi,
            )
            external_targets = [AisLiveVesselResponse(**item) for item in ext_raw]

    danger_count = sum(
        1 for grp in (ais_targets, fleet_targets, external_targets) for v in grp if v.is_danger
    )

    return AisLiveFeedResponse(
        vessel_id=vid,
        own_position=AisOwnPosition(**own_pos) if own_pos else None,
        ais_targets=ais_targets,
        fleet_targets=fleet_targets,
        external_targets=external_targets,
        danger_count=danger_count,
        external_provider=provider,
        external_enabled=external_enabled,
        attribution=attribution,
        updated_at=now_utc,
    )
