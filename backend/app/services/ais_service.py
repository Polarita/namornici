"""Modular AIS & Portal Fleet Radar service (onboard AIS, fleet, Open Waters AIS, AISHub)."""
from datetime import datetime, timedelta, timezone
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

import httpx
from sqlalchemy import exists, not_, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import AisTarget, GpsPoint, Logbook, User, Vessel
from app.services.collision_service import calculate_cpa_tcpa
from app.services.sse_hub import tracking_hub
from app.services.tracking_service import haversine_meters, parse_timestamp_utc, utcnow_naive

logger = logging.getLogger(__name__)

_SIGNALK_AIS_CTX_RE = re.compile(r"vessels\.(?:urn:mrn:imo:mmsi:|mmsi:)(\d{7,12})$", re.IGNORECASE)
_OPENWATERS_URL = "https://ais.openwaters.io/v1/vessels"
_AISHUB_URL = "https://data.aishub.net/ws.php"
_USER_AGENT = "Polarita-Namornici-Logbook/1.0 (https://denik.namornici.online)"
_MAX_BBOX_SPAN_DEG = 3.0
_MAX_CACHE_ENTRIES = 64

# In-memory TTL cache: key -> (monotonic_expires_at, vessels_list, attribution_list)
_external_cache: Dict[Tuple[Any, ...], Tuple[float, List[Dict[str, Any]], List[str]]] = {}


def _finite_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _clean_text(val: Any, max_len: int = 100) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    return s[:max_len]


def map_ais_ship_type(code: Any) -> Optional[str]:
    """Translate numeric AIS ship type code into concise Czech label."""
    if code is None or code == "":
        return None
    if isinstance(code, dict):
        if code.get("name"):
            return _clean_text(code.get("name"), 50)
        code = code.get("id")
    if isinstance(code, str) and not code.strip().isdigit():
        return _clean_text(code, 50)
    try:
        c = int(code)
    except (TypeError, ValueError):
        return _clean_text(code, 50)

    if c == 30:
        return "Rybářská"
    if c in (31, 32, 52):
        return "Remorkér"
    if c == 36:
        return "Plachetnice"
    if c == 37:
        return "Jachta"
    if 40 <= c <= 49:
        return "Rychloplavidlo"
    if 50 <= c <= 59:
        return "Speciální / SAR"
    if 60 <= c <= 69:
        return "Osobní / Trajekt"
    if 70 <= c <= 79:
        return "Nákladní"
    if 80 <= c <= 89:
        return "Tanker"
    if c <= 0:
        return None
    return f"Typ {c}"


def parse_signalk_ais_delta(payload: Any) -> Optional[Dict[str, Any]]:
    """Parse a Signal K delta targeting another vessel (non-self MMSI). Returns None for self/unknown."""
    if not isinstance(payload, dict):
        return None
    context = str(payload.get("context") or "").strip()
    if not context or context.lower().endswith("vessels.self"):
        return None
    match = _SIGNALK_AIS_CTX_RE.search(context)
    if not match:
        return None
    mmsi = match.group(1)

    updates = payload.get("updates")
    if not isinstance(updates, list) or not updates:
        return None

    out: Dict[str, Any] = {"mmsi": mmsi, "timestamp": utcnow_naive()}
    for upd in updates:
        if not isinstance(upd, dict):
            continue
        if upd.get("timestamp"):
            out["timestamp"] = parse_timestamp_utc(upd["timestamp"])
        values = upd.get("values") or []
        if not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            val = item.get("value")
            if val is None:
                continue
            if path == "navigation.position" and isinstance(val, dict):
                lat = _finite_float(val.get("latitude"))
                lon = _finite_float(val.get("longitude"))
                if lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                    out["latitude"] = lat
                    out["longitude"] = lon
            elif path == "navigation.speedOverGround":
                f = _finite_float(val)
                if f is not None and f >= 0:
                    out["speed"] = round(f * 1.943844, 2)
            elif path == "navigation.courseOverGroundTrue":
                f = _finite_float(val)
                if f is not None:
                    out["course"] = round(math.degrees(f) % 360.0, 1)
            elif path == "navigation.headingTrue":
                f = _finite_float(val)
                if f is not None:
                    out["heading"] = round(math.degrees(f) % 360.0, 1)
            elif path == "name":
                out["name"] = _clean_text(val, 100)
            elif path == "communication.callsignVhf":
                out["call_sign"] = _clean_text(val, 20)
            elif path == "design.aisShipType":
                out["ship_type"] = map_ais_ship_type(val)
            elif path == "navigation.destination.commonName":
                out["destination"] = _clean_text(val, 80)

    if "latitude" not in out or "longitude" not in out:
        return None
    return out


def parse_ais_ingest_payload(payload: Any) -> List[Dict[str, Any]]:
    """Normalize generic JSON / AIS-catcher HTTP JSON payloads into validated AIS target dicts."""
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("targets"), list):
            raw_items = payload["targets"]
        elif isinstance(payload.get("msgs"), list):
            raw_items = payload["msgs"]
        else:
            raw_items = [payload]
    else:
        return []

    parsed: List[Dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        mmsi_raw = item.get("mmsi")
        if mmsi_raw is None:
            continue
        mmsi = str(mmsi_raw).strip()
        if not mmsi or len(mmsi) > 20:
            continue
        lat = _finite_float(item.get("latitude") if item.get("latitude") is not None else item.get("lat"))
        lon_val = item.get("longitude")
        if lon_val is None:
            lon_val = item.get("lng") if item.get("lng") is not None else item.get("lon")
        lon = _finite_float(lon_val)
        if lat is None or lon is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue

        speed = _finite_float(item.get("speed") if item.get("speed") is not None else item.get("sog"))
        if speed is not None and speed < 0:
            speed = None
        course = _finite_float(item.get("course") if item.get("course") is not None else item.get("cog"))
        if course is not None:
            course = round(course % 360.0, 1)
        heading = _finite_float(item.get("heading"))
        if heading is not None:
            heading = round(heading % 360.0, 1)
        if heading == 511.0:
            heading = None

        ts_raw = item.get("timestamp") if item.get("timestamp") is not None else item.get("seen")
        parsed.append({
            "mmsi": mmsi,
            "name": _clean_text(item.get("name") or item.get("shipname"), 100),
            "call_sign": _clean_text(item.get("call_sign") or item.get("callsign"), 20),
            "ship_type": map_ais_ship_type(item.get("ship_type") if item.get("ship_type") is not None else item.get("shiptype")),
            "latitude": lat,
            "longitude": lon,
            "speed": round(speed, 2) if speed is not None else None,
            "course": course,
            "heading": heading,
            "timestamp": parse_timestamp_utc(ts_raw) if ts_raw is not None else utcnow_naive(),
        })
    return parsed


def compute_target_risk(
    own_pos: Optional[Dict[str, Any]],
    lat: float,
    lng: float,
    speed: Optional[float],
    course: Optional[float],
) -> Tuple[Optional[float], Optional[float], Optional[float], bool]:
    """Return (distance_nm, cpa_nm, tcpa_min, is_danger) relative to own_pos."""
    if not own_pos:
        return None, None, None, False
    own_lat = own_pos.get("latitude")
    own_lng = own_pos.get("longitude")
    if own_lat is None or own_lng is None:
        return None, None, None, False

    dist_nm = round(haversine_meters(own_lat, own_lng, lat, lng) / 1852.0, 2)
    cpa, tcpa = calculate_cpa_tcpa(
        lat1=float(own_lat),
        lng1=float(own_lng),
        speed1=float(own_pos.get("speed") or 0.0),
        course1=float(own_pos.get("course") or 0.0),
        lat2=float(lat),
        lng2=float(lng),
        speed2=float(speed or 0.0),
        course2=float(course or 0.0),
    )
    is_danger = bool(cpa is not None and cpa < 1.0 and tcpa is not None and 0.0 <= tcpa <= 20.0)
    return dist_nm, cpa, tcpa, is_danger


def serialize_ais_target(target: AisTarget, own_pos: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    dist_nm, cpa, tcpa, is_danger = (
        compute_target_risk(own_pos, target.latitude, target.longitude, target.speed, target.course)
        if own_pos
        else (None, target.cpa, target.tcpa, bool(target.is_danger))
    )
    return {
        "id": str(target.id),
        "source": target.source or "ais",
        "mmsi": target.mmsi,
        "name": target.name,
        "call_sign": target.call_sign,
        "ship_type": target.ship_type,
        "latitude": float(target.latitude),
        "longitude": float(target.longitude),
        "speed": float(target.speed) if target.speed is not None else None,
        "course": float(target.course) if target.course is not None else None,
        "heading": float(target.heading) if target.heading is not None else None,
        "distance_nm": dist_nm,
        "cpa": cpa,
        "tcpa": tcpa,
        "is_danger": is_danger,
        "timestamp": target.timestamp.isoformat() if target.timestamp else None,
        "vessel_id": str(target.vessel_id) if target.vessel_id else None,
    }


def get_own_vessel_position(db: Session, vessel_id: str, max_age_seconds: Optional[int] = None) -> Optional[Dict[str, Any]]:
    pt = db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == str(vessel_id))
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()
    if pt is None:
        return None
    ts = pt.timestamp
    if ts is not None and ts.tzinfo is not None:
        ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    if max_age_seconds is not None and ts is not None:
        if abs((utcnow_naive() - ts).total_seconds()) > max_age_seconds:
            return None
    return {
        "latitude": float(pt.latitude),
        "longitude": float(pt.longitude),
        "speed": float(pt.speed) if pt.speed is not None else None,
        "course": float(pt.course) if pt.course is not None else None,
        "timestamp": ts,
    }


def get_active_or_latest_logbook_id(db: Session, vessel_id: str) -> Optional[str]:
    vid = str(vessel_id)
    active = db.execute(
        select(Logbook.id)
        .where(Logbook.vessel_id == vid, Logbook.status == "active")
        .order_by(Logbook.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if active:
        return str(active)
    latest = db.execute(
        select(Logbook.id)
        .where(Logbook.vessel_id == vid)
        .order_by(Logbook.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    return str(latest) if latest else None


def upsert_ais_target(
    db: Session,
    *,
    vessel_id: str,
    logbook_id: Optional[str],
    target: Dict[str, Any],
    source: str = "ais",
    publish_sse: bool = True,
) -> AisTarget:
    """Insert or update an AIS target for a vessel/MMSI, computing CPA/TCPA if own GPS is fresh (<=30 min)."""
    vid = str(vessel_id)
    lid = str(logbook_id) if logbook_id else None
    now_utc = target.get("timestamp") or utcnow_naive()
    if isinstance(now_utc, datetime) and now_utc.tzinfo is not None:
        now_utc = now_utc.astimezone(timezone.utc).replace(tzinfo=None)

    own_pos = get_own_vessel_position(db, vid, max_age_seconds=1800)
    _, cpa, tcpa, is_danger = compute_target_risk(
        own_pos,
        float(target["latitude"]),
        float(target["longitude"]),
        target.get("speed"),
        target.get("course"),
    )

    mmsi = str(target["mmsi"]).strip()[:20]
    if lid:
        existing = db.execute(
            select(AisTarget)
            .where(AisTarget.mmsi == mmsi, or_(AisTarget.vessel_id == vid, AisTarget.logbook_id == lid))
            .order_by(AisTarget.timestamp.desc())
            .limit(1)
        ).scalar_one_or_none()
    else:
        existing = db.execute(
            select(AisTarget)
            .where(AisTarget.mmsi == mmsi, AisTarget.vessel_id == vid)
            .order_by(AisTarget.timestamp.desc())
            .limit(1)
        ).scalar_one_or_none()

    if existing is None:
        existing = AisTarget(
            id=str(uuid4()),
            vessel_id=vid,
            logbook_id=lid,
            mmsi=mmsi,
            source=source[:32],
            latitude=float(target["latitude"]),
            longitude=float(target["longitude"]),
        )
        db.add(existing)

    existing.vessel_id = vid
    if lid:
        existing.logbook_id = lid
    existing.source = source[:32]
    existing.latitude = float(target["latitude"])
    existing.longitude = float(target["longitude"])
    if target.get("name") is not None:
        existing.name = _clean_text(target.get("name"), 100)
    if target.get("call_sign") is not None:
        existing.call_sign = _clean_text(target.get("call_sign"), 20)
    if target.get("ship_type") is not None:
        existing.ship_type = _clean_text(target.get("ship_type"), 50)
    if target.get("speed") is not None:
        existing.speed = float(target["speed"])
    if target.get("course") is not None:
        existing.course = float(target["course"])
    if target.get("heading") is not None:
        existing.heading = float(target["heading"])
    existing.cpa = cpa
    existing.tcpa = tcpa
    existing.is_danger = is_danger
    existing.timestamp = now_utc
    db.flush()

    if publish_sse:
        tracking_hub.publish(vid, "ais_target", serialize_ais_target(existing, own_pos))
    return existing


def get_portal_fleet_targets(
    db: Session,
    *,
    current_vessel_id: str,
    current_user: User,
    own_pos: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return other public active portal voyages and current user's other active vessels (last 24h)."""
    cur_vid = str(current_vessel_id)
    now = utcnow_naive()
    results: List[Dict[str, Any]] = []
    seen_vessels = {cur_vid}

    # (a) Public active voyages (respect private_overlap guard just like get_public_widget)
    public_rows = db.execute(
        select(Logbook, Vessel, User.handle)
        .join(Vessel, Logbook.vessel_id == Vessel.id)
        .outerjoin(User, Vessel.owner_id == User.id)
        .where(Logbook.status == "active", Logbook.is_public.is_(True))
        .order_by(Logbook.created_at.desc())
        .limit(50)
    ).all()

    for lb, v, owner_handle in public_rows:
        vid = str(v.id)
        if vid in seen_vessels or not lb.started_at:
            continue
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
        if pt is None:
            continue
        seen_vessels.add(vid)
        dist_nm, cpa, tcpa, is_danger = compute_target_risk(own_pos, pt.latitude, pt.longitude, pt.speed, pt.course)
        if owner_handle and lb.slug:
            public_url = f"/@{owner_handle}/{lb.slug}"
        else:
            public_url = f"/public/logbook/{lb.id}"
        results.append({
            "id": f"fleet:{vid}",
            "source": "fleet",
            "mmsi": v.mmsi or f"FLEET-{vid[:8].upper()}",
            "name": v.name,
            "call_sign": v.call_sign,
            "ship_type": v.vessel_type or "Flotila Polarita",
            "latitude": float(pt.latitude),
            "longitude": float(pt.longitude),
            "speed": float(pt.speed) if pt.speed is not None else None,
            "course": float(pt.course) if pt.course is not None else None,
            "heading": float(pt.course) if pt.course is not None else None,
            "distance_nm": dist_nm,
            "cpa": cpa,
            "tcpa": tcpa,
            "is_danger": is_danger,
            "timestamp": pt.timestamp,
            "vessel_id": vid,
            "public_url": public_url,
            "skipper_handle": owner_handle,
        })

    # (b) Current user's other vessels updated in last 24h
    cutoff_24h = now - timedelta(hours=24)
    my_vessels = db.execute(
        select(Vessel).where(Vessel.owner_id == str(current_user.id), Vessel.id != cur_vid)
    ).scalars().all()
    for v in my_vessels:
        vid = str(v.id)
        if vid in seen_vessels:
            continue
        pt = db.execute(
            select(GpsPoint)
            .where(GpsPoint.vessel_id == vid, GpsPoint.timestamp >= cutoff_24h)
            .order_by(GpsPoint.timestamp.desc())
            .limit(1)
        ).scalar_one_or_none()
        if pt is None:
            continue
        seen_vessels.add(vid)
        dist_nm, cpa, tcpa, is_danger = compute_target_risk(own_pos, pt.latitude, pt.longitude, pt.speed, pt.course)
        results.append({
            "id": f"fleet:{vid}",
            "source": "fleet",
            "mmsi": v.mmsi or f"FLEET-{vid[:8].upper()}",
            "name": v.name,
            "call_sign": v.call_sign,
            "ship_type": v.vessel_type or "Vlastní flotila",
            "latitude": float(pt.latitude),
            "longitude": float(pt.longitude),
            "speed": float(pt.speed) if pt.speed is not None else None,
            "course": float(pt.course) if pt.course is not None else None,
            "heading": float(pt.course) if pt.course is not None else None,
            "distance_nm": dist_nm,
            "cpa": cpa,
            "tcpa": tcpa,
            "is_danger": is_danger,
            "timestamp": pt.timestamp,
            "vessel_id": vid,
            "public_url": None,
            "skipper_handle": getattr(current_user, "handle", None),
        })

    return results


def _clamp_bbox(min_lat: float, min_lon: float, max_lat: float, max_lon: float) -> Tuple[float, float, float, float]:
    c_lat = (min_lat + max_lat) / 2.0
    c_lon = (min_lon + max_lon) / 2.0
    lat_span = max(0.05, min(_MAX_BBOX_SPAN_DEG, abs(max_lat - min_lat)))
    lon_span = max(0.05, min(_MAX_BBOX_SPAN_DEG, abs(max_lon - min_lon)))
    return (
        max(-89.9, c_lat - lat_span / 2.0),
        max(-180.0, c_lon - lon_span / 2.0),
        min(89.9, c_lat + lat_span / 2.0),
        min(180.0, c_lon + lon_span / 2.0),
    )


def _evict_cache_if_needed(now_mono: float) -> None:
    if len(_external_cache) < _MAX_CACHE_ENTRIES:
        return
    expired = [k for k, (exp, _, _) in _external_cache.items() if exp <= now_mono]
    for k in expired:
        _external_cache.pop(k, None)
    while len(_external_cache) >= _MAX_CACHE_ENTRIES:
        oldest_key = next(iter(_external_cache))
        _external_cache.pop(oldest_key, None)


def _parse_openwaters_geojson(data: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    features = data.get("features") or []
    raw_attr = data.get("attribution")
    attributions: List[str] = []
    if isinstance(raw_attr, dict):
        for v in raw_attr.values():
            s = _clean_text(v, 200)
            if s and s not in attributions:
                attributions.append(s)
    elif isinstance(raw_attr, list):
        for v in raw_attr:
            s = _clean_text(v, 200)
            if s and s not in attributions:
                attributions.append(s)
    if not attributions:
        attributions = ["Open Waters AIS (https://openwaters.io/ais/)"]

    items: List[Dict[str, Any]] = []
    for feat in features:
        if not isinstance(feat, dict):
            continue
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates")
        if not isinstance(coords, list) or len(coords) < 2:
            continue
        lon = _finite_float(coords[0])
        lat = _finite_float(coords[1])
        if lat is None or lon is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        props = feat.get("properties") or {}
        kind = str(props.get("kind") or "").lower()
        if kind and kind not in ("vessel", "sar"):
            continue
        mmsi_val = props.get("mmsi") or feat.get("id")
        if mmsi_val is None:
            continue
        mmsi = str(mmsi_val).strip()[:20]
        if not mmsi:
            continue
        heading = _finite_float(props.get("heading"))
        if heading == 511.0:
            heading = None
        cog = _finite_float(props.get("cog"))
        sog = _finite_float(props.get("sog"))
        seen_raw = props.get("seen")
        items.append({
            "id": f"ow:{mmsi}",
            "source": "openwaters",
            "mmsi": mmsi,
            "name": _clean_text(props.get("name"), 100),
            "call_sign": _clean_text(props.get("callsign"), 20),
            "ship_type": map_ais_ship_type(props.get("type")),
            "flag": _clean_text(props.get("flag"), 8),
            "length_m": _finite_float(props.get("length")),
            "beam_m": _finite_float(props.get("beam")),
            "destination": _clean_text(props.get("destination"), 80),
            "latitude": lat,
            "longitude": lon,
            "speed": round(max(0.0, sog), 2) if sog is not None else None,
            "course": round(cog % 360.0, 1) if cog is not None else None,
            "heading": round(heading % 360.0, 1) if heading is not None else None,
            "timestamp": parse_timestamp_utc(seen_raw) if seen_raw else None,
            "vessel_id": None,
            "public_url": None,
            "skipper_handle": None,
        })
    return items, attributions


def _parse_aishub_json(data: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list):
        return [], ["AISHub (https://www.aishub.net)"]
    items: List[Dict[str, Any]] = []
    for row in data[1]:
        if not isinstance(row, dict):
            continue
        lat = _finite_float(row.get("LATITUDE"))
        lon = _finite_float(row.get("LONGITUDE"))
        mmsi_val = row.get("MMSI")
        if lat is None or lon is None or mmsi_val is None:
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        mmsi = str(mmsi_val).strip()[:20]
        heading = _finite_float(row.get("HEADING"))
        if heading == 511.0:
            heading = None
        cog = _finite_float(row.get("COG"))
        sog = _finite_float(row.get("SOG"))
        items.append({
            "id": f"ah:{mmsi}",
            "source": "aishub",
            "mmsi": mmsi,
            "name": _clean_text(row.get("NAME"), 100),
            "call_sign": _clean_text(row.get("CALLSIGN"), 20),
            "ship_type": map_ais_ship_type(row.get("TYPE")),
            "flag": None,
            "length_m": None,
            "beam_m": None,
            "destination": _clean_text(row.get("DEST"), 80),
            "latitude": lat,
            "longitude": lon,
            "speed": round(max(0.0, sog), 2) if sog is not None else None,
            "course": round(cog % 360.0, 1) if cog is not None else None,
            "heading": round(heading % 360.0, 1) if heading is not None else None,
            "timestamp": parse_timestamp_utc(row.get("TIME")) if row.get("TIME") else None,
            "vessel_id": None,
            "public_url": None,
            "skipper_handle": None,
        })
    return items, ["AISHub (https://www.aishub.net)"]


async def fetch_external_ais_targets(
    *,
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    own_pos: Optional[Dict[str, Any]] = None,
    own_mmsi: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Fetch live vessels from configured external AIS provider with TTL caching and graceful fallback."""
    provider = (settings.AIS_PROVIDER or "none").strip().lower()
    if provider == "none":
        return [], []
    if provider == "aishub" and not settings.AIS_API_KEY:
        return [], []

    c_min_lat, c_min_lon, c_max_lat, c_max_lon = _clamp_bbox(min_lat, min_lon, max_lat, max_lon)
    cache_key = (
        provider,
        round(c_min_lat, 1),
        round(c_min_lon, 1),
        round(c_max_lat, 1),
        round(c_max_lon, 1),
        int(settings.AIS_MAX_TARGETS),
    )

    now_mono = time.monotonic()
    cached = _external_cache.get(cache_key)
    raw_items: Optional[List[Dict[str, Any]]] = None
    attributions: List[str] = []

    if cached and cached[0] > now_mono:
        raw_items, attributions = cached[1], cached[2]
    else:
        try:
            async with httpx.AsyncClient(timeout=8.0, headers={"User-Agent": _USER_AGENT}) as client:
                if provider == "openwaters":
                    headers = {"User-Agent": _USER_AGENT}
                    if settings.AIS_API_KEY:
                        headers["Authorization"] = f"Bearer {settings.AIS_API_KEY}"
                    resp = await client.get(
                        _OPENWATERS_URL,
                        params={
                            "bbox": f"{c_min_lat:.4f},{c_min_lon:.4f},{c_max_lat:.4f},{c_max_lon:.4f}",
                            "limit": str(int(settings.AIS_MAX_TARGETS)),
                        },
                        headers=headers,
                    )
                    resp.raise_for_status()
                    raw_items, attributions = _parse_openwaters_geojson(resp.json())
                elif provider == "aishub":
                    resp = await client.get(
                        _AISHUB_URL,
                        params={
                            "username": settings.AIS_API_KEY,
                            "format": "1",
                            "output": "json",
                            "compress": "0",
                            "latmin": f"{c_min_lat:.4f}",
                            "latmax": f"{c_max_lat:.4f}",
                            "lonmin": f"{c_min_lon:.4f}",
                            "lonmax": f"{c_max_lon:.4f}",
                        },
                    )
                    resp.raise_for_status()
                    raw_items, attributions = _parse_aishub_json(resp.json())
                else:
                    return [], []
            _evict_cache_if_needed(now_mono)
            _external_cache[cache_key] = (
                now_mono + max(10, int(settings.AIS_CACHE_TTL_SECONDS)),
                raw_items,
                attributions,
            )
        except Exception as exc:
            logger.warning("External AIS fetch failed (%s): %s", provider, exc)
            return [], []

    own_mmsi_clean = str(own_mmsi).strip() if own_mmsi else None
    enriched: List[Dict[str, Any]] = []
    for item in (raw_items or []):
        if own_mmsi_clean and item["mmsi"] == own_mmsi_clean:
            continue
        dist_nm, cpa, tcpa, is_danger = compute_target_risk(
            own_pos, item["latitude"], item["longitude"], item.get("speed"), item.get("course")
        )
        copy_item = dict(item)
        copy_item["distance_nm"] = dist_nm
        copy_item["cpa"] = cpa
        copy_item["tcpa"] = tcpa
        copy_item["is_danger"] = is_danger
        enriched.append(copy_item)

    return enriched, list(attributions)
