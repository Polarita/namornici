"""Geo metadata enrichment for media uploads:
- Linear GPS interpolation from vessel gps_points by timestamp (time-matching)
- DJI drone .SRT flight telemetry parser (modern bracket tags + classic GPS(...))
- GoPro GPMF KLV GPS5/GPS9 + SCAL + GPSU extractor from raw MP4/MOV bytes
"""
from datetime import datetime, timedelta, timezone
import math
import re
import struct
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import GpsPoint

_DJI_BRACKET_LAT = re.compile(r"\[latitude\s*:\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)
_DJI_BRACKET_LON = re.compile(r"\[longitude\s*:\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)
_DJI_BRACKET_REL_ALT = re.compile(r"\[rel_alt\s*:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
_DJI_BRACKET_ABS_ALT = re.compile(r"abs_alt\s*:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
_DJI_CLASSIC_GPS = re.compile(
    r"GPS\s*\(\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)(?:\s*,\s*([+-]?\d+(?:\.\d+)?))?\s*\)",
    re.IGNORECASE,
)
_DJI_TIMESTAMP = re.compile(r"(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2}:\d{2})")
_GPSU_RE = re.compile(rb"(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(?:\.(\d+))?")


def _valid_lat_lon(lat: Optional[float], lon: Optional[float]) -> bool:
    if lat is None or lon is None:
        return False
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return False
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False
    # Ignore exact null-island fixes produced before GPS lock
    if abs(lat) < 1e-6 and abs(lon) < 1e-6:
        return False
    return True


def interpolate_gps_for_timestamp(
    db: Session,
    vessel_id: str,
    taken_dt: datetime,
    max_gap_minutes: int = 45,
) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    """Find or linearly interpolate vessel GPS position for a media timestamp."""
    if not vessel_id or taken_dt is None:
        return (None, None, None)
    if taken_dt.tzinfo is not None:
        taken_dt = taken_dt.astimezone(timezone.utc).replace(tzinfo=None)

    low_bound = taken_dt - timedelta(minutes=max_gap_minutes)
    high_bound = taken_dt + timedelta(minutes=max_gap_minutes)

    before = db.execute(
        select(GpsPoint)
        .where(
            GpsPoint.vessel_id == vessel_id,
            GpsPoint.timestamp <= taken_dt,
            GpsPoint.timestamp >= low_bound,
        )
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()

    after = db.execute(
        select(GpsPoint)
        .where(
            GpsPoint.vessel_id == vessel_id,
            GpsPoint.timestamp >= taken_dt,
            GpsPoint.timestamp <= high_bound,
        )
        .order_by(GpsPoint.timestamp.asc())
        .limit(1)
    ).scalar_one_or_none()

    if before and after:
        if before.id == after.id or before.timestamp == after.timestamp:
            if _valid_lat_lon(before.latitude, before.longitude):
                return (round(float(before.latitude), 6), round(float(before.longitude), 6), "track_interpolated")
            return (None, None, None)
        span_s = (after.timestamp - before.timestamp).total_seconds()
        if 0 < span_s <= max_gap_minutes * 2 * 60:
            ratio = (taken_dt - before.timestamp).total_seconds() / span_s
            ratio = max(0.0, min(1.0, ratio))
            lat = float(before.latitude) + (float(after.latitude) - float(before.latitude)) * ratio
            lon = float(before.longitude) + (float(after.longitude) - float(before.longitude)) * ratio
            if _valid_lat_lon(lat, lon):
                return (round(lat, 6), round(lon, 6), "track_interpolated")

    single = before or after
    if single and _valid_lat_lon(single.latitude, single.longitude):
        return (round(float(single.latitude), 6), round(float(single.longitude), 6), "track_interpolated")

    return (None, None, None)


def parse_dji_srt(raw_bytes: bytes) -> Dict[str, Any]:
    """Parse DJI drone SRT flight telemetry (modern bracket tags or classic GPS(...))."""
    if not raw_bytes:
        return {}
    text = raw_bytes.decode("utf-8", errors="replace")
    points: List[Tuple[float, float, Optional[float]]] = []
    first_ts: Optional[str] = None
    max_alt: Optional[float] = None

    for block in re.split(r"\r?\n\r?\n", text):
        if not block.strip():
            continue
        lat: Optional[float] = None
        lon: Optional[float] = None
        alt: Optional[float] = None

        mlat = _DJI_BRACKET_LAT.search(block)
        mlon = _DJI_BRACKET_LON.search(block)
        if mlat and mlon:
            try:
                lat = float(mlat.group(1))
                lon = float(mlon.group(1))
            except ValueError:
                lat = lon = None
            mrel = _DJI_BRACKET_REL_ALT.search(block)
            mabs = _DJI_BRACKET_ABS_ALT.search(block)
            alt_str = mrel.group(1) if mrel else (mabs.group(1) if mabs else None)
            if alt_str is not None:
                try:
                    alt = float(alt_str)
                except ValueError:
                    alt = None
        else:
            mcls = _DJI_CLASSIC_GPS.search(block)
            if mcls:
                # Classic DJI format is GPS(longitude, latitude, altitude)
                try:
                    lon = float(mcls.group(1))
                    lat = float(mcls.group(2))
                    if mcls.group(3) is not None:
                        alt = float(mcls.group(3))
                except ValueError:
                    lat = lon = alt = None

        if _valid_lat_lon(lat, lon):
            assert lat is not None and lon is not None
            points.append((round(lat, 6), round(lon, 6), round(alt, 1) if alt is not None and math.isfinite(alt) else None))
            if alt is not None and math.isfinite(alt):
                max_alt = alt if max_alt is None else max(max_alt, alt)
            if first_ts is None:
                mts = _DJI_TIMESTAMP.search(block)
                if mts:
                    first_ts = f"{mts.group(1)}T{mts.group(2)}"

    if not points:
        return {}

    return {
        "gps_latitude": points[0][0],
        "gps_longitude": points[0][1],
        "altitude_m": round(max_alt, 1) if max_alt is not None else None,
        "taken_at": first_ts,
        "points_count": len(points),
    }


def _parse_gpsu_bytes(raw: bytes) -> Optional[str]:
    m = _GPSU_RE.search(raw)
    if not m:
        return None
    try:
        yy, mo, dd, hh, mi, ss = (int(m.group(i)) for i in range(1, 7))
        year = 2000 + yy
        dt = datetime(year, mo, dd, hh, mi, ss)
        return dt.isoformat()
    except ValueError:
        return None


def _parse_gpmf_klv_slice(buf: bytes) -> Dict[str, Any]:
    """Scan a byte slice for GoPro GPMF KLV tuples (SCAL + GPS5 / GPS9 + GPSU)."""
    result: Dict[str, Any] = {}
    current_scales: List[float] = []
    pos = 0
    n = len(buf)

    while pos + 8 <= n:
        key = buf[pos : pos + 4]
        if not (
            key in (b"DEVC", b"STRM", b"SCAL", b"GPS5", b"GPS9", b"GPSU", b"GPSF")
            or all(32 <= b <= 126 for b in key)
        ):
            break

        type_ch = buf[pos + 4]
        struct_size = buf[pos + 5]
        repeat = struct.unpack(">H", buf[pos + 6 : pos + 8])[0]
        payload_len = struct_size * repeat
        padded_len = (payload_len + 3) & ~3
        if payload_len < 0 or pos + 8 + padded_len > n:
            break

        payload = buf[pos + 8 : pos + 8 + payload_len]
        pos += 8 + padded_len

        try:
            if type_ch == 0:
                sub = _parse_gpmf_klv_slice(payload)
                if sub:
                    for k, v in sub.items():
                        if v is not None and result.get(k) is None:
                            result[k] = v
                    if result.get("gps_latitude") is not None and result.get("taken_at") is not None:
                        return result
            elif key == b"SCAL" and struct_size == 4 and repeat >= 1 and type_ch in (ord("l"), ord("L")):
                fmt = ">i" if type_ch == ord("l") else ">I"
                scales = [struct.unpack(fmt, payload[i * 4 : (i + 1) * 4])[0] for i in range(min(repeat, 16))]
                if all(s != 0 for s in scales):
                    current_scales = [float(s) for s in scales]
            elif key == b"GPSU" and payload_len >= 12 and result.get("taken_at") is None:
                ts = _parse_gpsu_bytes(payload)
                if ts:
                    result["taken_at"] = ts
            elif key == b"GPS5" and type_ch == ord("l") and struct_size == 20 and repeat >= 1 and result.get("gps_latitude") is None:
                s_lat = current_scales[0] if len(current_scales) >= 1 else 1e7
                s_lon = current_scales[1] if len(current_scales) >= 2 else 1e7
                s_alt = current_scales[2] if len(current_scales) >= 3 else 1e3
                for idx in range(min(repeat, 100)):
                    vals = struct.unpack(">5i", payload[idx * 20 : (idx + 1) * 20])
                    lat = vals[0] / s_lat
                    lon = vals[1] / s_lon
                    alt = vals[2] / s_alt
                    if _valid_lat_lon(lat, lon):
                        result["gps_latitude"] = round(lat, 6)
                        result["gps_longitude"] = round(lon, 6)
                        if math.isfinite(alt) and -500.0 <= alt <= 12000.0:
                            result["altitude_m"] = round(alt, 1)
                        break
            elif key == b"GPS9" and struct_size == 32 and repeat >= 1 and result.get("gps_latitude") is None:
                s_lat = current_scales[0] if len(current_scales) >= 1 else 1e7
                s_lon = current_scales[1] if len(current_scales) >= 2 else 1e7
                s_alt = current_scales[2] if len(current_scales) >= 3 else 1e3
                for idx in range(min(repeat, 100)):
                    lat_i, lon_i, alt_i = struct.unpack(">3i", payload[idx * 32 : idx * 32 + 12])
                    lat = lat_i / s_lat
                    lon = lon_i / s_lon
                    alt = alt_i / s_alt
                    if _valid_lat_lon(lat, lon):
                        result["gps_latitude"] = round(lat, 6)
                        result["gps_longitude"] = round(lon, 6)
                        if math.isfinite(alt) and -500.0 <= alt <= 12000.0:
                            result["altitude_m"] = round(alt, 1)
                        break
        except (struct.error, ZeroDivisionError, ValueError, OverflowError):
            continue

    return result


def extract_gopro_gpmf_gps(raw_mp4: bytes) -> Dict[str, Any]:
    """Safely scan raw MP4/MOV bytes for GoPro GPMF DEVC blocks containing GPS5/GPS9."""
    if not raw_mp4 or len(raw_mp4) < 32:
        return {}
    # Find up to first 6 occurrences of DEVC container markers
    search_from = 0
    best: Dict[str, Any] = {}
    hits = 0
    while hits < 6:
        idx = raw_mp4.find(b"DEVC", search_from)
        if idx == -1 or idx + 8 > len(raw_mp4):
            break
        hits += 1
        try:
            type_ch = raw_mp4[idx + 4]
            struct_size = raw_mp4[idx + 5]
            repeat = struct.unpack(">H", raw_mp4[idx + 6 : idx + 8])[0]
            payload_len = struct_size * repeat
            if type_ch == 0 and 8 <= payload_len <= 256 * 1024 and idx + 8 + payload_len <= len(raw_mp4):
                parsed = _parse_gpmf_klv_slice(raw_mp4[idx : idx + 8 + payload_len])
                for k, v in parsed.items():
                    if v is not None and best.get(k) is None:
                        best[k] = v
                if best.get("gps_latitude") is not None and best.get("taken_at") is not None:
                    break
        except Exception:
            pass
        search_from = idx + 4

    # Fallback: scan near first GPS5/GPS9 marker if DEVC header was fragmented across chunks
    if best.get("gps_latitude") is None:
        for marker in (b"GPS5", b"GPS9"):
            idx = raw_mp4.find(marker)
            if idx != -1:
                start = max(0, idx - 128)
                end = min(len(raw_mp4), idx + 4096)
                window = raw_mp4[start:end]
                # Try finding a SCAL header right before GPS5/GPS9
                scal_idx = window.find(b"SCAL")
                scan_start = scal_idx if scal_idx != -1 and scal_idx < (idx - start) else (idx - start)
                parsed = _parse_gpmf_klv_slice(window[scan_start:])
                if parsed.get("gps_latitude") is not None:
                    for k, v in parsed.items():
                        if v is not None and best.get(k) is None:
                            best[k] = v
                    break

    if not _valid_lat_lon(best.get("gps_latitude"), best.get("gps_longitude")):
        return {}
    return best
