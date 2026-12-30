"""Zero-dependency H02 / HQ protocol decoder (SinoTrack ST-901L/905L/915L, ASCII '*' and binary '$')."""
import asyncio
from datetime import datetime, timezone
import logging
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

from . import is_valid_device_id

log = logging.getLogger("iot-gateway.h02")
MAX_ASCII_LINE = 1024


def _nmea_to_decimal(raw: str, hemi: str, deg_digits: int) -> float:
    if len(raw) < deg_digits + 2:
        raise ValueError(f"Invalid NMEA coordinate: {raw}")
    deg = int(raw[:deg_digits])
    minutes = float(raw[deg_digits:])
    val = deg + minutes / 60.0
    if hemi in ("S", "W"):
        val = -val
    elif hemi not in ("N", "E"):
        raise ValueError(f"Invalid hemisphere: {hemi}")
    return val


def _parse_dt(hhmmss: str, ddmmyy: str) -> str:
    hh = int(hhmmss[0:2])
    mm = int(hhmmss[2:4])
    ss = int(hhmmss[4:6])
    day = int(ddmmyy[0:2])
    mon = int(ddmmyy[2:4])
    year = 2000 + int(ddmmyy[4:6])
    dt = datetime(year, mon, day, hh, mm, ss, tzinfo=timezone.utc)
    return dt.isoformat()


def decode_h02_ascii(line: str) -> Tuple[Optional[str], List[Dict], Optional[bytes]]:
    """Decode *HQ,<id>,<cmd>,...# frame. Returns (device_id, records, ack_bytes)."""
    text = (line or "").strip()
    if not text.startswith("*") or not text.endswith("#"):
        raise ValueError("Invalid H02 ASCII framing")
    parts = text[1:-1].split(",")
    if len(parts) < 3 or parts[0] != "HQ":
        raise ValueError("Unsupported H02 header")
    dev_id = parts[1].strip()
    if not is_valid_device_id(dev_id):
        raise ValueError(f"Invalid H02 device id: {dev_id}")
    cmd = parts[2].strip().upper()

    if cmd == "HTBT":
        return dev_id, [], f"*HQ,{dev_id},HTBT#".encode("ascii")

    if cmd in ("V1", "V6") and len(parts) >= 13:
        hhmmss = parts[3].strip()
        validity = parts[4].strip().upper()
        ack = f"*HQ,{dev_id},V4,{cmd},{hhmmss}#".encode("ascii")
        if validity != "A":
            return dev_id, [], ack
        lat = _nmea_to_decimal(parts[5].strip(), parts[6].strip().upper(), 2)
        lon = _nmea_to_decimal(parts[7].strip(), parts[8].strip().upper(), 3)
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
            return dev_id, [], ack
        speed_kn = float(parts[9].strip() or "0")
        course = float(parts[10].strip() or "0") % 360.0
        ddmmyy = parts[11].strip()
        status_hex = parts[12].strip()
        ts_iso = _parse_dt(hhmmss, ddmmyy)
        rec: Dict = {
            "timestamp": ts_iso,
            "latitude": round(lat, 6),
            "longitude": round(lon, 6),
            "speed_kn": round(speed_kn, 2),
            "course": round(course, 1),
        }
        try:
            status_val = int(status_hex, 16)
            rec["ignition_on"] = bool((~status_val) & 0x00000400)
        except ValueError:
            pass
        return dev_id, [rec], ack

    return dev_id, [], None


def _bcd_digits(b: bytes) -> str:
    return "".join(f"{(x >> 4) & 0xF}{x & 0xF}" for x in b)


def decode_h02_binary(frame: bytes) -> Tuple[Optional[str], List[Dict]]:
    """Decode standard 32-byte H02 binary '$' (0x24) BCD GPS frame."""
    if len(frame) < 32 or frame[0] != 0x24:
        raise ValueError("Invalid H02 binary frame")
    dev_id = _bcd_digits(frame[1:6])
    if not is_valid_device_id(dev_id):
        raise ValueError(f"Invalid H02 binary id: {dev_id}")
    hhmmss = _bcd_digits(frame[6:9])
    ddmmyy = _bcd_digits(frame[9:12])
    lat_digits = _bcd_digits(frame[12:16])  # DDMMmmmm (8 digits)
    lon_digits = _bcd_digits(frame[17:21])  # DDDMMmmm + nibble in byte 21
    lon_last_nibble = (frame[21] >> 4) & 0xF
    flags = frame[21] & 0xF
    gps_valid = bool(flags & 0x02)
    is_north = bool(flags & 0x04)
    is_east = bool(flags & 0x08)

    if not gps_valid:
        return dev_id, []

    lat_raw = f"{lat_digits[:4]}.{lat_digits[4:]}"
    lon_all = f"{lon_digits}{lon_last_nibble}"
    lon_raw = f"{lon_all[:5]}.{lon_all[5:]}"
    lat = _nmea_to_decimal(lat_raw, "N" if is_north else "S", 2)
    lon = _nmea_to_decimal(lon_raw, "E" if is_east else "W", 3)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return dev_id, []

    spd_digits = _bcd_digits(frame[22:24])  # xxx.x -> 3 digits speed + high nibble of byte 23
    speed_kn = int(spd_digits[:3]) + int(spd_digits[3]) / 10.0 if len(spd_digits) == 4 else 0.0
    course_digits = _bcd_digits(frame[24:25])
    course = float(int(course_digits) * 10) % 360.0 if course_digits.isdigit() else 0.0
    ts_iso = _parse_dt(hhmmss, ddmmyy)
    rec: Dict = {
        "timestamp": ts_iso,
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "speed_kn": round(speed_kn, 2),
        "course": round(course, 1),
    }
    if len(frame) >= 29:
        status_val = int.from_bytes(frame[25:29], "big")
        rec["ignition_on"] = bool((~status_val) & 0x00000400)
    return dev_id, [rec]


async def handle_h02_session(
    first2: bytes,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    post_cb: Callable[[str, str, List[Dict]], Awaitable[dict]],
    idle_timeout: float = 30.0,
) -> None:
    peer = writer.get_extra_info("peername")
    buf = bytearray(first2)
    first_pass = True

    while True:
        if not first_pass:
            try:
                head = await asyncio.wait_for(reader.readexactly(1), timeout=idle_timeout)
            except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                break
            buf = bytearray(head)
        first_pass = False

        lead = buf[0]
        if lead == ord("*"):
            while b"#" not in buf:
                if len(buf) > MAX_ASCII_LINE:
                    log.warning("H02 ASCII line overflow from %s", peer)
                    return
                try:
                    chunk = await asyncio.wait_for(reader.read(256), timeout=idle_timeout)
                except asyncio.TimeoutError:
                    return
                if not chunk:
                    return
                buf.extend(chunk)
            end = buf.index(b"#")
            line = bytes(buf[: end + 1]).decode("ascii", errors="ignore")
            try:
                dev_id, records, ack = decode_h02_ascii(line)
            except ValueError as exc:
                log.warning("H02 ASCII decode failed (%s): %s", peer, exc)
                continue
            if ack:
                writer.write(ack)
                await writer.drain()
            if dev_id and records:
                res = await post_cb(dev_id, "h02", records)
                log.info("Forwarded %d H02 ASCII records for %s -> %s", len(records), dev_id, res.get("status"))
        elif lead == 0x24:  # '$'
            need = 32 - len(buf)
            if need > 0:
                try:
                    rest = await asyncio.wait_for(reader.readexactly(need), timeout=idle_timeout)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                    break
                buf.extend(rest)
            try:
                dev_id, records = decode_h02_binary(bytes(buf[:32]))
            except ValueError as exc:
                log.warning("H02 binary decode failed (%s): %s", peer, exc)
                continue
            if dev_id and records:
                res = await post_cb(dev_id, "h02", records)
                log.info("Forwarded %d H02 binary records for %s -> %s", len(records), dev_id, res.get("status"))
        else:
            break
