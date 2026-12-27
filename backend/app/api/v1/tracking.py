"""Live tracking API: token management, OwnTracks/OsmAnd ingest, Garmin sync, SSE streams."""
import asyncio
import base64
import math
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from jose import JWTError, jwt
from sqlalchemy import exists, func, not_, or_, select
from sqlalchemy.orm import Session

from app.access import require_logbook, require_vessel
from app.api.v1.auth import get_current_user, oauth2_scheme
from app.config import settings
from app.database import SessionLocal, get_db
from app.models import GpsPoint, LogEntry, Logbook, User, Vessel, VesselAutomationState, VesselTelemetrySnapshot, VesselTracker
from app.schemas import (
    TrackingTokenRotateResponse,
    VesselTrackerConfigResponse,
    VesselTrackerConfigUpdate,
    VesselTelemetryResponse,
)
from app.services.sse_hub import format_sse, tracking_hub
from app.services.ais_service import (
    get_active_or_latest_logbook_id,
    get_own_vessel_position,
    parse_ais_ingest_payload,
    parse_signalk_ais_delta,
    serialize_ais_target,
    upsert_ais_target,
)
from app.services.terrain_service import classify_point_terrain_fast
from app.services.tracking_service import (
    authenticate_tracker,
    generate_tracking_token,
    get_or_create_tracker,
    ingest_gps_point,
    parse_timestamp_utc,
    parse_signalk_delta,
    poll_garmin_tracker,
    publish_gps_point,
    publish_telemetry_snapshot,
    upsert_telemetry_snapshot,
    utcnow_naive,
    validate_garmin_kml_url,
)

router = APIRouter()

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def _build_config_response(tracker: VesselTracker) -> VesselTrackerConfigResponse:
    base = settings.APP_PUBLIC_URL.rstrip("/")
    return VesselTrackerConfigResponse(
        vessel_id=tracker.vessel_id,
        has_token=bool(tracker.token_hash),
        token_prefix=tracker.token_prefix,
        is_enabled=bool(tracker.is_enabled),
        garmin_kml_url=tracker.garmin_kml_url,
        has_garmin_password=bool(tracker.garmin_password),
        garmin_poll_interval_sec=int(tracker.garmin_poll_interval_sec or 300),
        last_garmin_poll_at=tracker.last_garmin_poll_at,
        last_garmin_status=tracker.last_garmin_status,
        last_point_at=tracker.last_point_at,
        last_source=tracker.last_source,
        owntracks_url=f"{base}/api/v1/tracking/ingest/owntracks",
        osmand_url=f"{base}/api/v1/tracking/ingest/osmand",
        signalk_url=f"{base}/api/v1/tracking/ingest/signalk",
        ais_url=f"{base}/api/v1/tracking/ingest/ais",
    )


def _extract_tracking_token(
    request: Request,
    query_token: Optional[str] = None,
    query_id: Optional[str] = None,
) -> Optional[str]:
    # 1. X-Tracking-Token
    header_tok = request.headers.get("x-tracking-token")
    if header_tok and header_tok.strip():
        return header_tok.strip()

    # 2. Authorization: Bearer / Basic
    auth_header = request.headers.get("authorization")
    if auth_header:
        parts = auth_header.split(None, 1)
        if len(parts) == 2:
            scheme, value = parts[0].lower(), parts[1].strip()
            if scheme == "bearer" and value:
                return value
            if scheme == "basic" and value:
                try:
                    decoded = base64.b64decode(value).decode("utf-8")
                    if ":" in decoded:
                        user_part, pass_part = decoded.split(":", 1)
                        if pass_part.strip():
                            return pass_part.strip()
                        if user_part.strip():
                            return user_part.strip()
                except Exception:
                    pass

    # 3. Query params token / id (Traccar/OsmAnd compatibility)
    if query_token and query_token.strip():
        return query_token.strip()
    if query_id and query_id.strip():
        return query_id.strip()
    return None


def _parse_float(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        num = float(value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _auth_user_short_session(token: str) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id: Optional[str] = payload.get("sub")
        if user_id is None or payload.get("type") != "access":
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None or not user.is_active:
            raise credentials_exception
        db.expunge(user)
        return user
    finally:
        db.close()


# ── Owner-only tracker configuration ─────────────────────────────────────

@router.get("/vessel/{vessel_id}/config", response_model=VesselTrackerConfigResponse)
def get_tracker_config(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)
    tracker = get_or_create_tracker(db, str(vessel_id))
    return _build_config_response(tracker)


@router.put("/vessel/{vessel_id}/config", response_model=VesselTrackerConfigResponse)
def update_tracker_config(
    vessel_id: UUID,
    data: VesselTrackerConfigUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)
    tracker = get_or_create_tracker(db, str(vessel_id))

    if data.is_enabled is not None:
        tracker.is_enabled = bool(data.is_enabled)

    if data.garmin_kml_url is not None:
        cleaned = data.garmin_kml_url.strip()
        if cleaned == "":
            tracker.garmin_kml_url = None
            tracker.last_garmin_status = None
        else:
            try:
                tracker.garmin_kml_url = validate_garmin_kml_url(cleaned)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))

    if data.clear_garmin_password:
        tracker.garmin_password = None
    elif data.garmin_password is not None and data.garmin_password != "":
        tracker.garmin_password = data.garmin_password

    if data.garmin_poll_interval_sec is not None:
        tracker.garmin_poll_interval_sec = int(data.garmin_poll_interval_sec)

    tracker.updated_at = utcnow_naive()
    db.flush()
    return _build_config_response(tracker)


@router.post("/vessel/{vessel_id}/token/rotate", response_model=TrackingTokenRotateResponse)
def rotate_tracking_token(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)
    tracker = get_or_create_tracker(db, str(vessel_id))
    raw_token, token_hash, token_prefix = generate_tracking_token()
    tracker.token_hash = token_hash
    tracker.token_prefix = token_prefix
    tracker.is_enabled = True
    tracker.updated_at = utcnow_naive()
    db.flush()
    return TrackingTokenRotateResponse(
        token=raw_token,
        token_prefix=token_prefix,
        config=_build_config_response(tracker),
    )


@router.delete("/vessel/{vessel_id}/token")
def revoke_tracking_token(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)
    tracker = get_or_create_tracker(db, str(vessel_id))
    tracker.token_hash = None
    tracker.token_prefix = None
    tracker.updated_at = utcnow_naive()
    db.flush()
    return {"status": "revoked"}


@router.post("/vessel/{vessel_id}/garmin/sync")
async def sync_garmin_now(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)
    tracker = get_or_create_tracker(db, str(vessel_id))
    if not tracker.garmin_kml_url:
        raise HTTPException(status_code=400, detail="Garmin MapShare KML URL není nastavena")
    return await poll_garmin_tracker(db, tracker)


# ── Tracking-token ingest endpoints (OwnTracks & OsmAnd/Traccar) ─────────

@router.post("/ingest/owntracks")
async def ingest_owntracks(
    request: Request,
    token: Optional[str] = None,
    id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    raw_token = _extract_tracking_token(request, query_token=token, query_id=id)
    tracker = authenticate_tracker(db, raw_token)
    if tracker is None:
        raise HTTPException(status_code=401, detail="Invalid or disabled tracking token")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object")

    msg_type = payload.get("_type")
    if msg_type is not None and msg_type != "location":
        return []

    lat = _parse_float(payload.get("lat"))
    lon = _parse_float(payload.get("lon"))
    if lat is None or lon is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise HTTPException(status_code=400, detail="Invalid or missing lat/lon coordinates")

    # OwnTracks reports velocity (vel) in km/h -> convert to knots
    vel_kmh = _parse_float(payload.get("vel"))
    speed_kn = round(max(0.0, vel_kmh) / 1.852, 2) if vel_kmh is not None else None
    course = _parse_float(payload.get("cog"))
    altitude = _parse_float(payload.get("alt"))
    ts = parse_timestamp_utc(payload.get("tst"))

    t_info = await classify_point_terrain_fast(lat, lon, altitude_m=altitude)
    point, created = ingest_gps_point(
        db,
        vessel_id=tracker.vessel_id,
        latitude=lat,
        longitude=lon,
        timestamp=ts,
        speed=speed_kn,
        course=course,
        altitude=altitude,
        source="owntracks",
        terrain=t_info.get("terrain"),
        water_depth_m=t_info.get("water_depth_m"),
        publish_sse=False,
    )
    db.commit()
    if created:
        publish_gps_point(point)
    return []


async def _handle_osmand(request: Request, db: Session):
    params = dict(request.query_params)
    if request.method == "POST":
        content_type = (request.headers.get("content-type") or "").lower()
        if "application/json" in content_type:
            try:
                body = await request.json()
                if isinstance(body, dict):
                    params.update(body)
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid JSON payload")
        elif "form" in content_type:
            try:
                form = await request.form()
                for k, v in form.items():
                    if isinstance(v, str):
                        params[k] = v
            except Exception:
                pass

    raw_token = _extract_tracking_token(
        request,
        query_token=str(params.get("token")) if params.get("token") is not None else None,
        query_id=str(params.get("id")) if params.get("id") is not None else None,
    )
    tracker = authenticate_tracker(db, raw_token)
    if tracker is None:
        raise HTTPException(status_code=401, detail="Invalid or disabled tracking token")

    lat = _parse_float(params.get("lat"))
    lon = _parse_float(params.get("lon"))
    if lat is None or lon is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise HTTPException(status_code=400, detail="Invalid or missing lat/lon coordinates")

    speed_kn = _parse_float(params.get("speed"))
    course = _parse_float(params.get("bearing") if params.get("bearing") is not None else params.get("course"))
    altitude = _parse_float(params.get("altitude") if params.get("altitude") is not None else params.get("alt"))
    ts = parse_timestamp_utc(params.get("timestamp"))

    t_info = await classify_point_terrain_fast(lat, lon, altitude_m=altitude)
    point, created = ingest_gps_point(
        db,
        vessel_id=tracker.vessel_id,
        latitude=lat,
        longitude=lon,
        timestamp=ts,
        speed=speed_kn,
        course=course,
        altitude=altitude,
        source="osmand",
        terrain=t_info.get("terrain"),
        water_depth_m=t_info.get("water_depth_m"),
        publish_sse=False,
    )
    db.commit()
    if created:
        publish_gps_point(point)

    return {"status": "ok", "created": created, "point_id": point.id}


@router.get("/ingest/osmand")
async def ingest_osmand_get(request: Request, db: Session = Depends(get_db)):
    return await _handle_osmand(request, db)


@router.post("/ingest/osmand")
async def ingest_osmand_post(request: Request, db: Session = Depends(get_db)):
    return await _handle_osmand(request, db)


# ── Server-Sent Events (SSE) live streams ────────────────────────────────

@router.get("/stream/vessel/{vessel_id}")
async def stream_vessel_gps(
    vessel_id: UUID,
    token: str = Depends(oauth2_scheme),
):
    current_user = _auth_user_short_session(token)
    db = SessionLocal()
    try:
        require_vessel(db, vessel_id, current_user)
    finally:
        db.close()

    vid = str(vessel_id)

    async def event_generator():
        queue = tracking_hub.subscribe(vid)
        try:
            yield format_sse("connected", {"vessel_id": vid})
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield format_sse(msg["event"], msg["data"])
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            tracking_hub.unsubscribe(vid, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


def _is_point_visible_in_public_logbook(logbook_id: str, point_ts_iso: Optional[str]) -> bool:
    if not point_ts_iso:
        return False
    pt_ts = parse_timestamp_utc(point_ts_iso)
    db = SessionLocal()
    try:
        lb = db.get(Logbook, logbook_id)
        if lb is None or lb.is_public is not True or not lb.vessel_id or not lb.started_at:
            return False
        if pt_ts < lb.started_at:
            return False
        if lb.ended_at is not None and pt_ts > lb.ended_at:
            return False
        private_overlap = db.execute(
            select(Logbook.id).where(
                Logbook.vessel_id == lb.vessel_id,
                or_(Logbook.is_public.is_(False), Logbook.is_public.is_(None)),
                or_(Logbook.started_at.is_(None), Logbook.started_at <= pt_ts),
                or_(Logbook.ended_at.is_(None), Logbook.ended_at >= pt_ts),
            ).limit(1)
        ).first()
        return private_overlap is None
    finally:
        db.close()


@router.get("/stream/public/logbook/{logbook_id}")
async def stream_public_logbook_gps(logbook_id: UUID):
    db = SessionLocal()
    try:
        lb = require_logbook(db, logbook_id, public=True)
        if not lb.vessel_id or not lb.started_at:
            raise HTTPException(
                status_code=409,
                detail="Public GPS stream requires a vessel and a voyage start time",
            )
        vid = str(lb.vessel_id)
        lb_id = str(lb.id)
    finally:
        db.close()

    async def event_generator():
        queue = tracking_hub.subscribe(vid)
        try:
            yield format_sse("connected", {"logbook_id": lb_id})
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                    if msg.get("event") == "gps_point":
                        if not _is_point_visible_in_public_logbook(lb_id, msg["data"].get("timestamp")):
                            continue
                    yield format_sse(msg["event"], msg["data"])
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            tracking_hub.unsubscribe(vid, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )

# ── Signal K / NMEA 2000 delta ingest & telemetry ────────────────────────

@router.post("/ingest/signalk")
async def ingest_signalk(
    request: Request,
    token: Optional[str] = None,
    id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    raw_token = _extract_tracking_token(request, query_token=token, query_id=id)
    tracker = authenticate_tracker(db, raw_token)
    if tracker is None:
        raise HTTPException(status_code=401, detail="Invalid or disabled tracking token")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    # If Signal K delta describes another vessel (MMSI), route to AIS targets without touching own GPS
    ais_data = parse_signalk_ais_delta(payload)
    if ais_data is not None:
        lb_id = get_active_or_latest_logbook_id(db, tracker.vessel_id)
        target = upsert_ais_target(
            db,
            vessel_id=tracker.vessel_id,
            logbook_id=lb_id,
            target=ais_data,
            source="signalk_ais",
            publish_sse=False,
        )
        db.commit()
        own_pos = get_own_vessel_position(db, tracker.vessel_id, max_age_seconds=1800)
        tracking_hub.publish(tracker.vessel_id, "ais_target", serialize_ais_target(target, own_pos))
        return {
            "status": "ok",
            "ais_ingested": 1,
            "mmsi": target.mmsi,
            "is_danger": bool(target.is_danger),
        }

    try:
        parsed = parse_signalk_delta(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    has_pos = parsed.get("latitude") is not None and parsed.get("longitude") is not None
    ts = parsed.get("timestamp") or utcnow_naive()

    point = None
    point_created = False
    if has_pos:
        t_info = await classify_point_terrain_fast(
            parsed["latitude"], parsed["longitude"], altitude_m=parsed.get("altitude")
        )
        point, point_created = ingest_gps_point(
            db,
            vessel_id=tracker.vessel_id,
            latitude=parsed["latitude"],
            longitude=parsed["longitude"],
            timestamp=ts,
            speed=parsed.get("speed"),
            course=parsed.get("course"),
            altitude=parsed.get("altitude"),
            source="signalk",
            terrain=t_info.get("terrain"),
            water_depth_m=t_info.get("water_depth_m"),
            publish_sse=False,
        )

    snap = upsert_telemetry_snapshot(
        db,
        tracker.vessel_id,
        parsed,
        timestamp=ts,
        source="signalk",
    )

    if not has_pos and snap is None:
        raise HTTPException(status_code=400, detail="No supported Signal K position or telemetry values found")

    db.commit()
    if point is not None and point_created:
        publish_gps_point(point)
    if snap is not None:
        publish_telemetry_snapshot(snap)

    return {
        "status": "ok",
        "point_created": point_created,
        "point_id": point.id if point is not None else None,
        "telemetry_updated": snap is not None,
    }


@router.post("/ingest/ais")
async def ingest_ais(
    request: Request,
    token: Optional[str] = None,
    id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Ingest onboard AIS targets (generic JSON list or AIS-catcher HTTP JSON)."""
    raw_token = _extract_tracking_token(request, query_token=token, query_id=id)
    tracker = authenticate_tracker(db, raw_token)
    if tracker is None:
        raise HTTPException(status_code=401, detail="Invalid or disabled tracking token")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    targets = parse_ais_ingest_payload(payload)
    if not targets:
        raise HTTPException(status_code=400, detail="No valid AIS targets found in payload")

    lb_id = get_active_or_latest_logbook_id(db, tracker.vessel_id)
    saved = []
    for item in targets[: int(settings.AIS_MAX_TARGETS)]:
        t = upsert_ais_target(
            db,
            vessel_id=tracker.vessel_id,
            logbook_id=lb_id,
            target=item,
            source="ais_ingest",
            publish_sse=False,
        )
        saved.append(t)
    db.commit()

    own_pos = get_own_vessel_position(db, tracker.vessel_id, max_age_seconds=1800)
    danger_count = 0
    for t in saved:
        if t.is_danger:
            danger_count += 1
        tracking_hub.publish(tracker.vessel_id, "ais_target", serialize_ais_target(t, own_pos))

    return {
        "status": "ok",
        "ingested": len(saved),
        "danger_count": danger_count,
    }


@router.get("/vessel/{vessel_id}/telemetry", response_model=VesselTelemetryResponse)
def get_vessel_telemetry(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user)
    snap = db.execute(
        select(VesselTelemetrySnapshot).where(VesselTelemetrySnapshot.vessel_id == str(vessel_id))
    ).scalar_one_or_none()
    if snap is None:
        raise HTTPException(status_code=404, detail="No telemetry data")
    return snap


# ── Anonymous Public Live Widget (for namornici.online/mapa/) ────────────

@router.get("/public/widget")
def get_public_widget(db: Session = Depends(get_db)):
    base = settings.APP_PUBLIC_URL.rstrip("/")
    now = utcnow_naive()
    logbooks = db.execute(
        select(Logbook, Vessel.name.label("joined_vessel_name"))
        .outerjoin(Vessel, Logbook.vessel_id == Vessel.id)
        .where(Logbook.status == "active", Logbook.is_public.is_(True))
        .order_by(Logbook.created_at.desc())
        .limit(10)
    ).all()

    items = []
    for lb, joined_name in logbooks:
        entries_count = db.execute(
            select(func.count(LogEntry.id)).where(LogEntry.logbook_id == lb.id)
        ).scalar() or 0

        state_val = "UNKNOWN"
        latest_point_dict = None
        sse_url = None

        if lb.vessel_id and lb.started_at:
            sse_url = f"{base}/api/v1/tracking/stream/public/logbook/{lb.id}"
            end_dt = lb.ended_at or now
            private_overlap = exists(select(Logbook.id).where(
                Logbook.vessel_id == lb.vessel_id,
                or_(Logbook.is_public.is_(False), Logbook.is_public.is_(None)),
                or_(Logbook.started_at.is_(None), Logbook.started_at <= GpsPoint.timestamp),
                or_(Logbook.ended_at.is_(None), Logbook.ended_at >= GpsPoint.timestamp),
            ))
            pt = db.execute(
                select(GpsPoint).where(
                    GpsPoint.vessel_id == lb.vessel_id,
                    GpsPoint.timestamp >= lb.started_at,
                    GpsPoint.timestamp <= end_dt,
                    not_(private_overlap),
                ).order_by(GpsPoint.timestamp.desc()).limit(1)
            ).scalar_one_or_none()
            if pt is not None:
                latest_point_dict = {
                    "latitude": float(pt.latitude),
                    "longitude": float(pt.longitude),
                    "speed": float(pt.speed) if pt.speed is not None else None,
                    "course": float(pt.course) if pt.course is not None else None,
                    "timestamp": pt.timestamp.isoformat() if pt.timestamp else None,
                    "source": pt.source,
                }
            auto_row = db.execute(
                select(VesselAutomationState.state).where(VesselAutomationState.vessel_id == lb.vessel_id)
            ).scalar_one_or_none()
            if auto_row:
                state_val = auto_row

        items.append({
            "id": lb.id,
            "title": lb.title,
            "vessel_name": joined_name or lb.vessel_name or "Plavidlo",
            "voyage_from": lb.voyage_from,
            "voyage_to": lb.voyage_to,
            "entries_count": int(entries_count),
            "state": state_val,
            "public_url": f"{base}/public/logbook/{lb.id}",
            "sse_url": sse_url,
            "latest_point": latest_point_dict,
        })

    return {"updated_at": now.isoformat(), "voyages": items}
