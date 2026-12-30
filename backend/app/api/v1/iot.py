"""Polarita Hardware IoT Trackers API:
- Admin provisioning by IMEI with one-time claim code & QR payload
- User Zero-Touch claim binding to an owned vessel
- Internal gateway ingest authenticated by X-IoT-Gateway-Key
"""
import hashlib
import hmac
import re
import secrets
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import require_vessel
from app.api.v1.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import HardwareTracker, User, Vessel
from app.schemas import (
    HardwareTrackerClaimRequest,
    HardwareTrackerProvisionRequest,
    HardwareTrackerProvisionResponse,
    HardwareTrackerResponse,
    HardwareTrackerUpdateRequest,
    IoTGatewayIngestRequest,
)
from app.services.terrain_service import classify_point_terrain_fast
from app.services.tracking_service import (
    ingest_gps_point,
    parse_timestamp_utc,
    publish_telemetry_snapshot,
    upsert_telemetry_snapshot,
    utcnow_naive,
)

router = APIRouter()
_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def _normalize_imei(raw: str, allow_short: bool = False) -> str:
    digits = re.sub(r"[\s-]+", "", str(raw or ""))
    pat = r"\d{10,15}" if allow_short else r"\d{15}"
    if not re.fullmatch(pat, digits):
        msg = "IMEI / Device ID musí obsahovat 10 až 15 číslic." if allow_short else "IMEI musí obsahovat přesně 15 číslic."
        raise HTTPException(status_code=400, detail=msg)
    return digits


def _generate_claim_code() -> str:
    a = "".join(secrets.choice(_ALPHABET) for _ in range(4))
    b = "".join(secrets.choice(_ALPHABET) for _ in range(4))
    return f"PLR-{a}-{b}"


def _hash_claim_code(raw: str) -> str:
    normalized = re.sub(r"[\s]+", "", str(raw or "")).upper()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _serialize(db: Session, t: HardwareTracker) -> HardwareTrackerResponse:
    vname = None
    if t.vessel_id:
        v = db.get(Vessel, str(t.vessel_id))
        vname = v.name if v else None
    return HardwareTrackerResponse(
        id=t.id,
        imei=t.imei,
        model=t.model or "Teltonika ATC700",
        label=t.label,
        owner_id=t.owner_id,
        vessel_id=t.vessel_id,
        vessel_name=vname,
        is_enabled=bool(t.is_enabled),
        claimed=bool(t.owner_id and t.vessel_id),
        last_seen_at=t.last_seen_at,
        last_latitude=t.last_latitude,
        last_longitude=t.last_longitude,
        battery_v=t.battery_v,
        backup_battery_v=t.backup_battery_v,
        ignition_on=t.ignition_on,
        bilge_alarm=t.bilge_alarm,
        ble_temp_c=t.ble_temp_c,
        ble_humidity_pct=t.ble_humidity_pct,
        gsm_signal=t.gsm_signal,
        satellites=t.satellites,
        created_at=t.created_at,
        updated_at=t.updated_at,
    )


def _require_admin(user: User) -> None:
    if (user.role or "").lower() != "admin":
        raise HTTPException(status_code=403, detail="Pouze administrátor může registrovat nové HW trackery.")


@router.post("/admin/provision", response_model=HardwareTrackerProvisionResponse, status_code=201)
def provision_tracker(
    data: HardwareTrackerProvisionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_admin(current_user)
    imei = _normalize_imei(data.imei)
    claim_code = _generate_claim_code()
    claim_hash = _hash_claim_code(claim_code)

    tracker = db.execute(
        select(HardwareTracker).where(HardwareTracker.imei == imei)
    ).scalar_one_or_none()
    now = utcnow_naive()
    if tracker is None:
        tracker = HardwareTracker(
            imei=imei,
            model=(data.model or "Teltonika ATC700").strip()[:64],
            label=data.label.strip()[:120] if data.label else None,
            claim_code_hash=claim_hash,
            is_enabled=True,
            created_at=now,
            updated_at=now,
        )
        db.add(tracker)
    else:
        tracker.model = (data.model or tracker.model or "Teltonika ATC700").strip()[:64]
        if data.label is not None:
            tracker.label = data.label.strip()[:120] or None
        tracker.claim_code_hash = claim_hash
        tracker.updated_at = now
    db.flush()

    return HardwareTrackerProvisionResponse(
        tracker=_serialize(db, tracker),
        claim_code=claim_code,
        qr_payload=f"polarita://claim?imei={imei}&code={claim_code}",
    )


@router.post("/claim", response_model=HardwareTrackerResponse)
def claim_tracker(
    data: HardwareTrackerClaimRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    imei = _normalize_imei(data.imei)
    vessel = require_vessel(db, data.vessel_id, current_user, owner_only=True)

    tracker = db.execute(
        select(HardwareTracker).where(HardwareTracker.imei == imei)
    ).scalar_one_or_none()
    if tracker is None or not tracker.claim_code_hash:
        raise HTTPException(status_code=404, detail="Tracker nebyl nalezen nebo již byl spárován.")

    candidate_hash = _hash_claim_code(data.claim_code)
    if not hmac.compare_digest(tracker.claim_code_hash, candidate_hash):
        raise HTTPException(status_code=403, detail="Neplatný párovací claim kód.")

    tracker.owner_id = str(current_user.id)
    tracker.vessel_id = str(vessel.id)
    tracker.claim_code_hash = None  # single-use
    tracker.is_enabled = True
    if data.label is not None and data.label.strip():
        tracker.label = data.label.strip()[:120]
    tracker.updated_at = utcnow_naive()
    db.flush()
    return _serialize(db, tracker)


@router.get("/my", response_model=List[HardwareTrackerResponse])
def list_my_trackers(
    include_all: bool = Query(False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    is_admin = (current_user.role or "").lower() == "admin"
    if include_all and is_admin:
        rows = db.execute(
            select(HardwareTracker).order_by(HardwareTracker.created_at.desc())
        ).scalars().all()
    else:
        rows = db.execute(
            select(HardwareTracker)
            .where(HardwareTracker.owner_id == str(current_user.id))
            .order_by(HardwareTracker.created_at.desc())
        ).scalars().all()
    return [_serialize(db, r) for r in rows]


@router.patch("/{tracker_id}", response_model=HardwareTrackerResponse)
def update_tracker(
    tracker_id: UUID,
    data: HardwareTrackerUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tracker = db.get(HardwareTracker, str(tracker_id))
    if tracker is None:
        raise HTTPException(status_code=404, detail="Tracker not found")
    is_admin = (current_user.role or "").lower() == "admin"
    if str(tracker.owner_id) != str(current_user.id) and not is_admin:
        raise HTTPException(status_code=403, detail="Forbidden")

    if data.vessel_id is not None:
        vessel = require_vessel(db, data.vessel_id, current_user, owner_only=True)
        tracker.vessel_id = str(vessel.id)
    if data.label is not None:
        tracker.label = data.label.strip()[:120] or None
    if data.is_enabled is not None:
        tracker.is_enabled = bool(data.is_enabled)
    tracker.updated_at = utcnow_naive()
    db.flush()
    return _serialize(db, tracker)


@router.delete("/{tracker_id}")
def delete_tracker(
    tracker_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tracker = db.get(HardwareTracker, str(tracker_id))
    if tracker is None:
        raise HTTPException(status_code=404, detail="Tracker not found")
    is_admin = (current_user.role or "").lower() == "admin"
    if str(tracker.owner_id) != str(current_user.id) and not is_admin:
        raise HTTPException(status_code=403, detail="Forbidden")
    db.delete(tracker)
    db.flush()
    return {"status": "deleted"}


@router.post("/ingest")
async def ingest_from_gateway(
    payload: IoTGatewayIngestRequest,
    x_iot_gateway_key: Optional[str] = Header(default=None, alias="X-IoT-Gateway-Key"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    expected = settings.IOT_GATEWAY_KEY
    if not expected:
        raise HTTPException(status_code=503, detail="IoT gateway secret is not configured")
    if not x_iot_gateway_key or not hmac.compare_digest(x_iot_gateway_key.strip(), expected.strip()):
        raise HTTPException(status_code=401, detail="Invalid gateway key")

    imei = _normalize_imei(payload.imei, allow_short=True)
    tracker = db.execute(
        select(HardwareTracker).where(HardwareTracker.imei == imei)
    ).scalar_one_or_none()
    if tracker is None and len(imei) == 10:
        candidates = [
            t for t in db.execute(select(HardwareTracker).where(HardwareTracker.is_enabled.is_(True))).scalars().all()
            if t.imei and len(t.imei) == 15 and (t.imei[4:14] == imei or t.imei.endswith(imei))
        ]
        if len(candidates) == 1:
            tracker = candidates[0]
    if tracker is None or not tracker.is_enabled or not tracker.vessel_id:
        return {"accepted": 0, "status": "unassigned"}

    accepted = 0
    latest_ts = tracker.last_seen_at
    for rec in payload.records:
        ts = parse_timestamp_utc(rec.timestamp)
        terrain_info = await classify_point_terrain_fast(rec.latitude, rec.longitude)
        terrain = terrain_info.get("terrain", "water") if isinstance(terrain_info, dict) else (terrain_info[0] if isinstance(terrain_info, tuple) else str(terrain_info or "water"))
        activity_mode: Optional[str] = None
        if terrain != "land" and rec.ignition_on is True and (rec.speed_kn or 0.0) >= 1.0:
            activity_mode = "UNDERWAY_MOTOR"
        elif terrain != "land" and rec.ignition_on is False and (rec.speed_kn or 0.0) >= 1.5:
            activity_mode = "UNDERWAY_SAIL"

        _pt, created = ingest_gps_point(
            db,
            vessel_id=str(tracker.vessel_id),
            latitude=rec.latitude,
            longitude=rec.longitude,
            timestamp=ts,
            speed=rec.speed_kn,
            course=rec.course,
            altitude=rec.altitude_m,
            source=f"iot:{payload.protocol[:20]}",
            terrain=terrain,
            activity_mode=activity_mode,
            publish_sse=True,
        )
        if created:
            accepted += 1

        if latest_ts is None or ts >= latest_ts:
            latest_ts = ts
            tracker.last_seen_at = ts
            tracker.last_latitude = rec.latitude
            tracker.last_longitude = rec.longitude
            if rec.battery_v is not None:
                tracker.battery_v = rec.battery_v
            if rec.backup_battery_v is not None:
                tracker.backup_battery_v = rec.backup_battery_v
            if rec.ignition_on is not None:
                tracker.ignition_on = rec.ignition_on
            if rec.bilge_alarm is not None:
                tracker.bilge_alarm = rec.bilge_alarm
            if rec.ble_temp_c is not None:
                tracker.ble_temp_c = rec.ble_temp_c
            if rec.ble_humidity_pct is not None:
                tracker.ble_humidity_pct = rec.ble_humidity_pct
            if rec.gsm_signal is not None:
                tracker.gsm_signal = rec.gsm_signal
            if rec.satellites is not None:
                tracker.satellites = rec.satellites

        snap = upsert_telemetry_snapshot(
            db,
            str(tracker.vessel_id),
            {
                "battery_v": rec.battery_v,
                "temperature_c": rec.ble_temp_c,
            },
            timestamp=ts,
            source=payload.protocol[:20],
        )
        if snap is not None:
            publish_telemetry_snapshot(snap)

    tracker.updated_at = utcnow_naive()
    db.flush()
    return {"accepted": accepted, "status": "ok", "vessel_id": str(tracker.vessel_id)}
