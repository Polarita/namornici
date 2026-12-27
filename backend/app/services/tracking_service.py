"""Live tracking token auth, GPS ingestion, dedupe, and SSRF-safe Garmin inReach KML poller."""
import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import logging
import math
import re
import secrets
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from defusedxml import ElementTree as DefusedET
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import GpsPoint, Vessel, VesselTracker, VesselTelemetrySnapshot
from app.services.sse_hub import tracking_hub

logger = logging.getLogger(__name__)

ALLOWED_GARMIN_HOSTS = frozenset({
    "share.garmin.com",
    "explore.garmin.com",
    "inreach.garmin.com",
})
MAX_GARMIN_KML_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_GARMIN_REDIRECTS = 2
GARMIN_HTTP_TIMEOUT = 15.0
GARMIN_POLL_LOOP_INTERVAL = 60.0

_NUMBER_UNIT_RE = re.compile(r"^\s*([+-]?\d+(?:[.,]\d+)?)\s*(.*)$")


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_naive_utc(dt: Optional[datetime]) -> datetime:
    if dt is None:
        return utcnow_naive()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def parse_timestamp_utc(value: Any) -> datetime:
    """Parse Unix timestamp or ISO-8601 string into naive UTC datetime."""
    if value is None or value == "":
        return utcnow_naive()
    if isinstance(value, datetime):
        return to_naive_utc(value)
    if isinstance(value, (int, float)):
        ts = float(value)
        if not math.isfinite(ts):
            return utcnow_naive()
        # Handle milliseconds timestamps (e.g. from OsmAnd / JS clients)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)
        except (OSError, OverflowError, ValueError):
            return utcnow_naive()
    raw = str(value).strip()
    if not raw:
        return utcnow_naive()
    # Numeric string (unix seconds or millis)
    try:
        num = float(raw)
        if math.isfinite(num):
            return parse_timestamp_utc(num)
    except ValueError:
        pass
    # ISO-8601
    iso = raw.replace("Z", "+00:00")
    try:
        return to_naive_utc(datetime.fromisoformat(iso))
    except ValueError:
        pass
    # Common Garmin UTC string format e.g. "12/25/2026 3:30:00 PM"
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%m/%d/%Y %I:%M:%S %p",
        "%m/%d/%Y %H:%M:%S",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return utcnow_naive()


def hash_tracking_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_tracking_token() -> Tuple[str, str, str]:
    """Return (plaintext_token, sha256_hash, display_prefix)."""
    raw = f"lbk_{secrets.token_urlsafe(32)}"
    return raw, hash_tracking_token(raw), raw[:12]


def get_or_create_tracker(db: Session, vessel_id: str) -> VesselTracker:
    vid = str(vessel_id)
    tracker = db.execute(
        select(VesselTracker).where(VesselTracker.vessel_id == vid)
    ).scalar_one_or_none()
    if tracker is None:
        tracker = VesselTracker(vessel_id=vid, is_enabled=True, garmin_poll_interval_sec=300)
        db.add(tracker)
        db.flush()
    return tracker


def authenticate_tracker(db: Session, raw_token: Optional[str]) -> Optional[VesselTracker]:
    """Authenticate an incoming tracking token using SHA-256 + constant-time compare."""
    if not raw_token:
        return None
    candidate = raw_token.strip()
    if not candidate or len(candidate) > 256:
        return None
    digest = hash_tracking_token(candidate)
    tracker = db.execute(
        select(VesselTracker).where(VesselTracker.token_hash == digest)
    ).scalar_one_or_none()
    if tracker is None or not tracker.token_hash:
        return None
    if not hmac.compare_digest(tracker.token_hash, digest):
        return None
    if not tracker.is_enabled:
        return None
    if db.get(Vessel, tracker.vessel_id) is None:
        return None
    return tracker


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    c = 2.0 * math.asin(min(1.0, math.sqrt(max(0.0, a))))
    return r * c


def bearing_degrees(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def serialize_gps_point(point: GpsPoint) -> Dict[str, Any]:
    return {
        "id": int(point.id) if point.id is not None else None,
        "vessel_id": str(point.vessel_id),
        "timestamp": point.timestamp.isoformat() if point.timestamp else None,
        "latitude": float(point.latitude),
        "longitude": float(point.longitude),
        "speed": float(point.speed) if point.speed is not None else None,
        "course": float(point.course) if point.course is not None else None,
        "altitude": float(point.altitude) if point.altitude is not None else None,
        "source": point.source or "gps",
        "terrain": point.terrain,
        "activity_mode": point.activity_mode,
        "water_depth_m": float(point.water_depth_m) if point.water_depth_m is not None else None,
    }


def publish_gps_point(point: GpsPoint) -> int:
    return tracking_hub.publish(point.vessel_id, "gps_point", serialize_gps_point(point))


def ingest_gps_point(
    db: Session,
    *,
    vessel_id: str,
    latitude: float,
    longitude: float,
    timestamp: Optional[datetime] = None,
    speed: Optional[float] = None,
    course: Optional[float] = None,
    altitude: Optional[float] = None,
    source: str = "tracker",
    raw_nmea: Optional[str] = None,
    terrain: Optional[str] = None,
    activity_mode: Optional[str] = None,
    water_depth_m: Optional[float] = None,
    publish_sse: bool = True,
) -> Tuple[GpsPoint, bool]:
    """Validate, deduplicate (±2s & <1e-5°), compute fallback SOG/COG, persist, and optionally emit SSE."""
    lat = float(latitude)
    lon = float(longitude)
    if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError("Invalid coordinates")

    ts = to_naive_utc(timestamp)
    vid = str(vessel_id)

    # Deduplication check: ±2 seconds and < 1e-5 deg (~1.1 m)
    from datetime import timedelta
    existing = db.execute(
        select(GpsPoint).where(
            GpsPoint.vessel_id == vid,
            GpsPoint.timestamp >= ts - timedelta(seconds=2),
            GpsPoint.timestamp <= ts + timedelta(seconds=2),
            GpsPoint.latitude >= lat - 1e-5,
            GpsPoint.latitude <= lat + 1e-5,
            GpsPoint.longitude >= lon - 1e-5,
            GpsPoint.longitude <= lon + 1e-5,
        ).limit(1)
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    clean_speed: Optional[float] = None
    if speed is not None and math.isfinite(float(speed)):
        clean_speed = max(0.0, float(speed))

    clean_course: Optional[float] = None
    if course is not None and math.isfinite(float(course)):
        clean_course = float(course) % 360.0

    clean_alt: Optional[float] = None
    if altitude is not None and math.isfinite(float(altitude)):
        clean_alt = float(altitude)

    # Auto SOG/COG from previous point when missing and 5 <= dt <= 3600s
    if clean_speed is None or clean_course is None:
        prev = db.execute(
            select(GpsPoint)
            .where(GpsPoint.vessel_id == vid, GpsPoint.timestamp < ts)
            .order_by(GpsPoint.timestamp.desc())
            .limit(1)
        ).scalar_one_or_none()
        if prev is not None:
            dt_sec = (ts - prev.timestamp).total_seconds()
            if 5.0 <= dt_sec <= 3600.0:
                dist_m = haversine_meters(prev.latitude, prev.longitude, lat, lon)
                if clean_speed is None:
                    clean_speed = round((dist_m / dt_sec) * 1.943844, 2)
                if clean_course is None and dist_m >= 1.0:
                    clean_course = round(bearing_degrees(prev.latitude, prev.longitude, lat, lon), 1)

    point = GpsPoint(
        vessel_id=vid,
        timestamp=ts,
        latitude=lat,
        longitude=lon,
        speed=clean_speed,
        course=clean_course,
        altitude=clean_alt,
        source=(source or "tracker")[:50],
        raw_nmea=raw_nmea,
        terrain=terrain,
        activity_mode=activity_mode,
        water_depth_m=water_depth_m,
    )
    db.add(point)
    db.flush()

    tracker = db.execute(
        select(VesselTracker).where(VesselTracker.vessel_id == vid)
    ).scalar_one_or_none()
    if tracker is not None:
        if tracker.last_point_at is None or ts >= tracker.last_point_at:
            tracker.last_point_at = ts
            tracker.last_source = point.source
        tracker.updated_at = utcnow_naive()
        db.flush()

    if publish_sse:
        publish_gps_point(point)

    return point, True


# ── SSRF-safe Garmin inReach MapShare KML ────────────────────────────────

def validate_garmin_kml_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Garmin KML URL is empty")
    if len(raw) > 1024:
        raise ValueError("Garmin KML URL is too long")
    parsed = urlsplit(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError("Garmin KML URL must use https://")
    if parsed.username or parsed.password:
        raise ValueError("Garmin KML URL must not contain credentials")
    if parsed.fragment:
        raise ValueError("Garmin KML URL must not contain a fragment")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_GARMIN_HOSTS:
        raise ValueError(
            "Garmin KML URL host must be one of: " + ", ".join(sorted(ALLOWED_GARMIN_HOSTS))
        )
    if parsed.port not in (None, 443):
        raise ValueError("Garmin KML URL must use standard HTTPS port 443")
    if not parsed.path or not parsed.path.strip("/"):
        raise ValueError("Garmin KML URL must include a feed path")
    return raw


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_value_with_unit(raw: str) -> Tuple[Optional[float], str]:
    match = _NUMBER_UNIT_RE.match(raw or "")
    if not match:
        return None, ""
    num_str = match.group(1).replace(",", ".")
    unit = match.group(2).strip().lower()
    try:
        val = float(num_str)
    except ValueError:
        return None, unit
    if not math.isfinite(val):
        return None, unit
    return val, unit


def parse_garmin_kml(xml_bytes: bytes) -> List[Dict[str, Any]]:
    """Safely parse Garmin inReach MapShare KML using defusedxml."""
    if not xml_bytes or not xml_bytes.strip():
        return []
    root = DefusedET.fromstring(xml_bytes)
    results: List[Dict[str, Any]] = []

    for elem in root.iter():
        if _local_tag(elem.tag) != "Placemark":
            continue

        coords_text: Optional[str] = None
        when_text: Optional[str] = None
        ext_data: Dict[str, str] = {}

        for child in elem.iter():
            ltag = _local_tag(child.tag)
            if ltag == "coordinates" and child.text and coords_text is None:
                coords_text = child.text.strip()
            elif ltag == "when" and child.text and when_text is None:
                when_text = child.text.strip()
            elif ltag == "Data":
                name = child.attrib.get("name")
                if not name:
                    continue
                for sub in child:
                    if _local_tag(sub.tag) == "value" and sub.text is not None:
                        ext_data[name.strip().lower()] = sub.text.strip()
                        break

        if not coords_text:
            continue
        # KML format: lon,lat[,alt]
        first_tuple = coords_text.split()[0]
        parts = [p.strip() for p in first_tuple.split(",")]
        if len(parts) < 2:
            continue
        try:
            lon = float(parts[0])
            lat = float(parts[1])
            alt = float(parts[2]) if len(parts) >= 3 and parts[2] else None
        except ValueError:
            continue
        if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue

        speed_kn: Optional[float] = None
        if "velocity" in ext_data:
            v, unit = _parse_value_with_unit(ext_data["velocity"])
            if v is not None:
                if "km/h" in unit or "kph" in unit:
                    speed_kn = round(v / 1.852, 2)
                elif "mph" in unit:
                    speed_kn = round(v * 0.868976, 2)
                elif "m/s" in unit:
                    speed_kn = round(v * 1.943844, 2)
                else:
                    speed_kn = round(v, 2)

        course_deg: Optional[float] = None
        if "course" in ext_data:
            c, _ = _parse_value_with_unit(ext_data["course"])
            if c is not None:
                course_deg = round(c % 360.0, 1)

        if alt is None and "elevation" in ext_data:
            e, unit = _parse_value_with_unit(ext_data["elevation"])
            if e is not None:
                alt = round(e * 0.3048, 2) if "ft" in unit else round(e, 2)

        ts_raw = when_text or ext_data.get("time utc") or ext_data.get("time")
        ts = parse_timestamp_utc(ts_raw)

        results.append({
            "latitude": lat,
            "longitude": lon,
            "altitude": alt,
            "speed": speed_kn,
            "course": course_deg,
            "timestamp": ts,
        })

    results.sort(key=lambda item: item["timestamp"])
    return results


async def _fetch_garmin_kml_bytes(url: str, password: Optional[str]) -> bytes:
    current_url = validate_garmin_kml_url(url)
    auth = ("", password) if password else None

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(GARMIN_HTTP_TIMEOUT),
        follow_redirects=False,
        headers={"User-Agent": "Logbook-LiveTracker/1.0 (+https://denik.namornici.online)"},
    ) as client:
        for _ in range(MAX_GARMIN_REDIRECTS + 1):
            async with client.stream("GET", current_url, auth=auth) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        raise RuntimeError("Garmin redirect missing Location header")
                    next_url = urljoin(current_url, location)
                    current_url = validate_garmin_kml_url(next_url)
                    continue
                if resp.status_code == 401:
                    raise RuntimeError("Garmin MapShare vyžaduje heslo nebo je neplatné (401)")
                if resp.status_code >= 400:
                    raise RuntimeError(f"Garmin feed vrátil HTTP {resp.status_code}")

                chunks: List[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_GARMIN_KML_BYTES:
                        raise RuntimeError("Garmin KML feed přesahuje limit 5 MiB")
                    chunks.append(chunk)
                return b"".join(chunks)

    raise RuntimeError("Příliš mnoho přesměrování z Garmin feedu")


async def poll_garmin_tracker(db: Session, tracker: VesselTracker) -> Dict[str, Any]:
    now = utcnow_naive()
    if not tracker.garmin_kml_url:
        raise ValueError("Garmin KML URL není nastavena")

    try:
        validated_url = validate_garmin_kml_url(tracker.garmin_kml_url)
        xml_bytes = await _fetch_garmin_kml_bytes(validated_url, tracker.garmin_password)
        parsed_points = parse_garmin_kml(xml_bytes)

        new_points: List[GpsPoint] = []
        for item in parsed_points:
            pt, created = ingest_gps_point(
                db,
                vessel_id=tracker.vessel_id,
                latitude=item["latitude"],
                longitude=item["longitude"],
                timestamp=item["timestamp"],
                speed=item["speed"],
                course=item["course"],
                altitude=item["altitude"],
                source="garmin_inreach",
                publish_sse=False,
            )
            if created:
                new_points.append(pt)

        status_msg = f"OK ({len(new_points)} nových / {len(parsed_points)} v KML)"
        tracker.last_garmin_poll_at = now
        tracker.last_garmin_status = status_msg[:255]
        tracker.updated_at = now
        db.commit()

        for pt in new_points:
            publish_gps_point(pt)

        return {
            "status": "ok",
            "parsed": len(parsed_points),
            "created": len(new_points),
            "message": tracker.last_garmin_status,
        }
    except Exception as exc:
        err_msg = f"Chyba: {str(exc)}"[:255]
        tracker.last_garmin_poll_at = now
        tracker.last_garmin_status = err_msg
        tracker.updated_at = now
        db.commit()
        logger.warning("Garmin poll failed for vessel %s: %s", tracker.vessel_id, err_msg)
        return {
            "status": "error",
            "parsed": 0,
            "created": 0,
            "message": err_msg,
        }


async def run_garmin_poller() -> None:
    """Background asyncio task polling enabled Garmin inReach MapShare feeds."""
    logger.info("Garmin inReach KML poller started")
    try:
        await asyncio.sleep(15.0)
        while True:
            db = SessionLocal()
            try:
                now = utcnow_naive()
                trackers = db.execute(
                    select(VesselTracker).where(
                        VesselTracker.is_enabled.is_(True),
                        VesselTracker.garmin_kml_url.is_not(None),
                        VesselTracker.garmin_kml_url != "",
                    )
                ).scalars().all()
                for tracker in trackers:
                    interval = max(60, int(tracker.garmin_poll_interval_sec or 300))
                    if tracker.last_garmin_poll_at is None or (now - tracker.last_garmin_poll_at).total_seconds() >= interval:
                        await poll_garmin_tracker(db, tracker)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                db.rollback()
                logger.warning("Garmin poller loop error: %s", exc)
            finally:
                db.close()

            await asyncio.sleep(GARMIN_POLL_LOOP_INTERVAL)
    except asyncio.CancelledError:
        logger.info("Garmin inReach KML poller stopped")
        raise


# ── Signal K / NMEA 2000 Delta Parser & Telemetry Snapshot ───────────────

_TELEMETRY_FIELDS = (
    "wind_speed_kn",
    "wind_dir_deg",
    "depth_m",
    "pressure_hpa",
    "temperature_c",
    "engine_hours",
    "fuel_pct",
    "battery_v",
)


def _finite_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def parse_signalk_delta(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Parse a Signal K delta JSON message into normalized GPS + marine telemetry fields."""
    if not isinstance(payload, dict):
        raise ValueError("Signal K payload must be a JSON object")
    updates = payload.get("updates")
    if not isinstance(updates, list) or not updates:
        raise ValueError("Signal K payload must contain non-empty 'updates' array")

    parsed: Dict[str, Any] = {"timestamp": None}
    for upd in updates:
        if not isinstance(upd, dict):
            continue
        if upd.get("timestamp"):
            parsed["timestamp"] = parse_timestamp_utc(upd["timestamp"])
        values = upd.get("values") or []
        if not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            val = item.get("value")
            if not path or val is None:
                continue

            if path == "navigation.position" and isinstance(val, dict):
                lat = _finite_float(val.get("latitude"))
                lon = _finite_float(val.get("longitude"))
                if lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                    parsed["latitude"] = lat
                    parsed["longitude"] = lon
            elif path == "navigation.speedOverGround":
                f = _finite_float(val)
                if f is not None and f >= 0:
                    parsed["speed"] = round(f * 1.943844, 2)
            elif path == "navigation.courseOverGroundTrue":
                f = _finite_float(val)
                if f is not None:
                    parsed["course"] = round(math.degrees(f) % 360.0, 1)
            elif path == "navigation.gnss.altitude":
                f = _finite_float(val)
                if f is not None:
                    parsed["altitude"] = round(f, 2)
            elif path in ("environment.wind.speedTrue", "environment.wind.speedApparent"):
                f = _finite_float(val)
                if f is not None and f >= 0:
                    if path == "environment.wind.speedTrue" or "wind_speed_kn" not in parsed:
                        parsed["wind_speed_kn"] = round(f * 1.943844, 2)
            elif path in ("environment.wind.directionTrue", "environment.wind.angleApparent"):
                f = _finite_float(val)
                if f is not None:
                    if path == "environment.wind.directionTrue" or "wind_dir_deg" not in parsed:
                        parsed["wind_dir_deg"] = round(math.degrees(f) % 360.0, 1)
            elif path == "environment.outside.pressure":
                f = _finite_float(val)
                if f is not None and f > 0:
                    parsed["pressure_hpa"] = round(f / 100.0 if f > 2000.0 else f, 1)
            elif path == "environment.outside.temperature":
                f = _finite_float(val)
                if f is not None:
                    parsed["temperature_c"] = round(f - 273.15 if f > 150.0 else f, 1)
            elif path in ("environment.depth.belowKeel", "environment.depth.belowTransducer"):
                f = _finite_float(val)
                if f is not None and f >= 0:
                    if path == "environment.depth.belowKeel" or "depth_m" not in parsed:
                        parsed["depth_m"] = round(f, 2)
            elif path.startswith("propulsion.") and path.endswith(".runTime"):
                f = _finite_float(val)
                if f is not None and f >= 0:
                    parsed["engine_hours"] = round(f / 3600.0, 2)
            elif path.startswith("tanks.fuel.") and path.endswith(".currentLevel"):
                f = _finite_float(val)
                if f is not None and f >= 0:
                    pct = f * 100.0 if f <= 1.0 else f
                    parsed["fuel_pct"] = round(min(100.0, max(0.0, pct)), 1)
            elif path.startswith("electrical.batteries.") and path.endswith(".voltage"):
                f = _finite_float(val)
                if f is not None and f >= 0:
                    parsed["battery_v"] = round(f, 2)

    return parsed


def serialize_telemetry_snapshot(snap: VesselTelemetrySnapshot) -> Dict[str, Any]:
    return {
        "vessel_id": str(snap.vessel_id),
        "timestamp": snap.timestamp.isoformat() if snap.timestamp else None,
        "wind_speed_kn": snap.wind_speed_kn,
        "wind_dir_deg": snap.wind_dir_deg,
        "depth_m": snap.depth_m,
        "pressure_hpa": snap.pressure_hpa,
        "temperature_c": snap.temperature_c,
        "engine_hours": snap.engine_hours,
        "fuel_pct": snap.fuel_pct,
        "battery_v": snap.battery_v,
        "source": snap.source or "signalk",
    }


def publish_telemetry_snapshot(snap: VesselTelemetrySnapshot) -> int:
    return tracking_hub.publish(snap.vessel_id, "telemetry", serialize_telemetry_snapshot(snap))


def upsert_telemetry_snapshot(
    db: Session,
    vessel_id: str,
    telemetry: Dict[str, Any],
    *,
    timestamp: Optional[datetime] = None,
    source: str = "signalk",
) -> Optional[VesselTelemetrySnapshot]:
    present = {k: telemetry[k] for k in _TELEMETRY_FIELDS if telemetry.get(k) is not None}
    if not present:
        return None
    vid = str(vessel_id)
    ts = to_naive_utc(timestamp)
    snap = db.execute(
        select(VesselTelemetrySnapshot).where(VesselTelemetrySnapshot.vessel_id == vid)
    ).scalar_one_or_none()
    if snap is None:
        snap = VesselTelemetrySnapshot(vessel_id=vid, timestamp=ts, source=source[:50])
        db.add(snap)
    for k, v in present.items():
        setattr(snap, k, v)
    snap.timestamp = ts
    snap.source = source[:50]
    snap.updated_at = utcnow_naive()
    db.flush()
    return snap
