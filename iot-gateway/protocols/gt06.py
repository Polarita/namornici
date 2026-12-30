"""Zero-dependency GT06 / Concox protocol decoder (Jimi LL301, MiCODUS, Wanway, 4G 0x22/0xA0)."""
import asyncio
from datetime import datetime, timezone
import logging
import struct
from typing import Any, Awaitable, Callable, Dict, List, Optional

from . import KNOTS_PER_KMH, is_valid_imei

log = logging.getLogger("iot-gateway.gt06")

_VOLTAGE_MAP = {0: 3.3, 1: 3.5, 2: 3.65, 3: 3.8, 4: 3.95, 5: 4.1, 6: 4.2}


def crc16_itu(data: bytes) -> int:
    """Standard GT06 CRC-16-ITU-T (X.25 reflected, poly 0x8408, init 0xFFFF, xorout 0xFFFF)."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
    return (crc ^ 0xFFFF) & 0xFFFF


def build_gt06_ack(protocol_no: int, serial: int) -> bytes:
    """Build standard 10-byte GT06 ACK packet: 78 78 05 <proto> <serial> <crc> 0D 0A."""
    body = struct.pack(">BBH", 0x05, protocol_no & 0xFF, serial & 0xFFFF)
    crc = crc16_itu(body)
    return b"\x78\x78" + body + struct.pack(">H", crc) + b"\x0d\x0a"


def _bcd_to_imei(data: bytes) -> str:
    digits = "".join(f"{(b >> 4) & 0xF}{b & 0xF}" for b in data)
    return digits.lstrip("0")[-15:] if len(digits) >= 15 else digits


def _parse_location_payload(proto: int, payload: bytes) -> Optional[Dict[str, Any]]:
    if len(payload) < 18:
        return None
    year = 2000 + payload[0]
    month, day, hour, minute, second = payload[1:6]
    sats = payload[6] & 0x0F
    lat_raw, lon_raw = struct.unpack(">II", payload[7:15])
    speed_kmh = payload[15]
    course_status = struct.unpack(">H", payload[16:18])[0]

    # Bit 12: GPS positioned (real-time/valid), Bit 11: East=0 / West=1, Bit 10: North=1 / South=0
    gps_valid = bool(course_status & 0x1000)
    is_west = bool(course_status & 0x0800)
    is_north = bool(course_status & 0x0400)
    course = float(course_status & 0x03FF) % 360.0

    if not gps_valid:
        return None

    lat = lat_raw / 1800000.0
    lon = lon_raw / 1800000.0
    if not is_north:
        lat = -lat
    if is_west:
        lon = -lon
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None

    ts_iso = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc).isoformat()
    rec: Dict[str, Any] = {
        "timestamp": ts_iso,
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "speed_kn": round(speed_kmh * KNOTS_PER_KMH, 2),
        "course": round(course, 1),
        "satellites": int(sats),
    }

    # 4G GT06 0x22 packet carries ACC byte after LBS block (offset 18 + 8 = 26)
    if proto == 0x22 and len(payload) >= 27:
        acc = payload[26]
        if acc in (0, 1):
            rec["ignition_on"] = bool(acc)
    # 0xA0 carries extended MCC/MNC (9 bytes) then ACC at offset 27
    elif proto == 0xA0 and len(payload) >= 28:
        acc = payload[27]
        if acc in (0, 1):
            rec["ignition_on"] = bool(acc)
    return rec


def parse_gt06_frame(frame: bytes) -> Dict[str, Any]:
    """Parse complete GT06 0x7878 or 0x7979 frame with strict CRC verification."""
    if len(frame) < 10:
        raise ValueError("GT06 frame too short")
    hdr = frame[:2]
    if hdr not in (b"\x78\x78", b"\x79\x79"):
        raise ValueError("Invalid GT06 start bytes")
    if frame[-2:] != b"\x0d\x0a":
        raise ValueError("Invalid GT06 stop bytes")

    if hdr == b"\x78\x78":
        length = frame[2]
        if len(frame) != length + 5:
            raise ValueError("GT06 length mismatch")
        crc_data = frame[2 : 3 + length - 2]
        proto = frame[3]
        payload = frame[4 : 3 + length - 4]
        serial = struct.unpack(">H", frame[3 + length - 4 : 3 + length - 2])[0]
        crc_expected = struct.unpack(">H", frame[3 + length - 2 : 3 + length])[0]
    else:
        length = struct.unpack(">H", frame[2:4])[0]
        if len(frame) != length + 6:
            raise ValueError("GT06 extended length mismatch")
        crc_data = frame[2 : 4 + length - 2]
        proto = frame[4]
        payload = frame[5 : 4 + length - 4]
        serial = struct.unpack(">H", frame[4 + length - 4 : 4 + length - 2])[0]
        crc_expected = struct.unpack(">H", frame[4 + length - 2 : 4 + length])[0]

    crc_actual = crc16_itu(crc_data)
    if crc_actual != crc_expected:
        raise ValueError(f"GT06 CRC mismatch: expected {crc_expected:#x}, got {crc_actual:#x}")

    out: Dict[str, Any] = {"protocol_no": proto, "serial": serial, "ack": None, "records": []}

    if proto == 0x01:
        imei = _bcd_to_imei(payload[:8])
        if not is_valid_imei(imei):
            raise ValueError(f"Invalid GT06 IMEI: {imei}")
        out["type"] = "login"
        out["imei"] = imei
        out["ack"] = build_gt06_ack(proto, serial)
    elif proto in (0x12, 0x22, 0xA0):
        out["type"] = "location"
        rec = _parse_location_payload(proto, payload)
        if rec:
            out["records"].append(rec)
    elif proto in (0x16, 0x26):
        out["type"] = "alarm"
        rec = _parse_location_payload(0x12, payload)
        if rec:
            out["records"].append(rec)
        out["ack"] = build_gt06_ack(proto, serial)
    elif proto == 0x13:
        out["type"] = "heartbeat"
        if len(payload) >= 3:
            term_info = payload[0]
            volt_lvl = payload[1]
            gsm_lvl = payload[2]
            out["status"] = {
                "ignition_on": bool(term_info & 0x02),
                "backup_battery_v": _VOLTAGE_MAP.get(volt_lvl),
                "gsm_signal": int(min(5, gsm_lvl)),
            }
        out["ack"] = build_gt06_ack(proto, serial)
    else:
        out["type"] = "other"

    return out


async def handle_gt06_session(
    first2: bytes,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    post_cb: Callable[[str, str, List[Dict[str, Any]]], Awaitable[dict]],
    idle_timeout: float = 30.0,
) -> None:
    peer = writer.get_extra_info("peername")
    imei: Optional[str] = None
    last_status: Dict[str, Any] = {}
    hdr = first2
    first_pass = True

    while True:
        if not first_pass:
            try:
                hdr = await asyncio.wait_for(reader.readexactly(2), timeout=idle_timeout)
            except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                break
        first_pass = False

        if hdr == b"\x78\x78":
            len_b = await asyncio.wait_for(reader.readexactly(1), timeout=idle_timeout)
            length = len_b[0]
            if length < 5:
                break
            rest = await asyncio.wait_for(reader.readexactly(length + 2), timeout=idle_timeout)
            frame = hdr + len_b + rest
        elif hdr == b"\x79\x79":
            len_b = await asyncio.wait_for(reader.readexactly(2), timeout=idle_timeout)
            length = struct.unpack(">H", len_b)[0]
            if length < 5 or length > 4096:
                break
            rest = await asyncio.wait_for(reader.readexactly(length + 2), timeout=idle_timeout)
            frame = hdr + len_b + rest
        else:
            log.warning("Unexpected GT06 header from %s", peer)
            break

        try:
            parsed = parse_gt06_frame(frame)
        except ValueError as exc:
            log.warning("GT06 decode failed (%s): %s", peer, exc)
            continue

        if parsed.get("type") == "login":
            imei = parsed["imei"]
            log.info("Accepted GT06 login from IMEI %s (%s)", imei, peer)
        elif parsed.get("type") == "heartbeat" and parsed.get("status"):
            last_status = {k: v for k, v in parsed["status"].items() if v is not None}

        if parsed.get("ack"):
            writer.write(parsed["ack"])
            await writer.drain()

        if imei and parsed.get("records"):
            for rec in parsed["records"]:
                for k, v in last_status.items():
                    rec.setdefault(k, v)
            res = await post_cb(imei, "gt06", parsed["records"])
            log.info("Forwarded %d GT06 records for %s -> %s", len(parsed["records"]), imei, res.get("status"))
