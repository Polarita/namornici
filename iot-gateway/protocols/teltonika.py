"""Pure-Python zero-dependency Teltonika Codec 8 (0x08) & Codec 8 Extended (0x8E) decoder."""
import asyncio
from datetime import datetime, timezone
import logging
import struct
from typing import Any, Awaitable, Callable, Dict, List, Tuple

from . import KNOTS_PER_KMH, is_valid_imei

log = logging.getLogger("iot-gateway.teltonika")
MAX_PACKET_BYTES = 65536


def crc16_ibm(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def _read_int(buf: bytes, pos: int, size: int, signed: bool = False) -> Tuple[int, int]:
    val = int.from_bytes(buf[pos : pos + size], "big", signed=signed)
    return val, pos + size


def _apply_io(io_map: Dict[int, bytes], rec: Dict[str, Any]) -> None:
    def u_int(io_id: int):
        b = io_map.get(io_id)
        return int.from_bytes(b, "big", signed=False) if b else None

    def s_int(io_id: int):
        b = io_map.get(io_id)
        return int.from_bytes(b, "big", signed=True) if b else None

    ign = u_int(239)
    if ign is not None:
        rec["ignition_on"] = bool(ign)
    bilge = u_int(1)
    if bilge is not None:
        rec["bilge_alarm"] = bool(bilge)
    ext_mv = u_int(66)
    if ext_mv is not None:
        rec["battery_v"] = round(ext_mv / 1000.0, 2)
    bat_mv = u_int(67)
    if bat_mv is not None:
        rec["backup_battery_v"] = round(bat_mv / 1000.0, 2)
    gsm = u_int(21)
    if gsm is not None:
        rec["gsm_signal"] = int(gsm)
    temp_raw = s_int(25)
    if temp_raw is not None:
        rec["ble_temp_c"] = round(temp_raw / 100.0, 2)
    hum_raw = u_int(86)
    if hum_raw is not None:
        rec["ble_humidity_pct"] = round(hum_raw / 100.0 if hum_raw > 100 else float(hum_raw), 1)


def decode_avl_packet(packet: bytes) -> Tuple[str, List[Dict[str, Any]]]:
    """Decode full Teltonika TCP frame (4-zero preamble + 4-byte length + data + 4-byte CRC-16)."""
    if len(packet) < 15:
        raise ValueError("Packet too short")
    preamble = struct.unpack(">I", packet[0:4])[0]
    if preamble != 0:
        raise ValueError("Invalid preamble")
    data_len = struct.unpack(">I", packet[4:8])[0]
    if data_len < 3 or 8 + data_len + 4 > len(packet):
        raise ValueError("Invalid data length")
    data = packet[8 : 8 + data_len]
    crc_expected = struct.unpack(">I", packet[8 + data_len : 12 + data_len])[0]
    crc_actual = crc16_ibm(data)
    if crc_actual != crc_expected:
        raise ValueError(f"CRC mismatch: expected {crc_expected:#x}, got {crc_actual:#x}")

    codec_id = data[0]
    if codec_id not in (0x08, 0x8E):
        raise ValueError(f"Unsupported codec ID: {codec_id:#x}")
    is_ext = codec_id == 0x8E
    protocol = "codec8e" if is_ext else "codec8"
    id_size = 2 if is_ext else 1
    cnt_size = 2 if is_ext else 1

    count1 = data[1]
    pos = 2
    records: List[Dict[str, Any]] = []

    for _ in range(count1):
        ts_ms, pos = _read_int(data, pos, 8)
        _prio = data[pos]
        pos += 1
        lon_i, pos = _read_int(data, pos, 4, signed=True)
        lat_i, pos = _read_int(data, pos, 4, signed=True)
        alt_m, pos = _read_int(data, pos, 2, signed=True)
        angle_deg, pos = _read_int(data, pos, 2)
        sats = data[pos]
        pos += 1
        speed_kmh, pos = _read_int(data, pos, 2)

        _event_io_id, pos = _read_int(data, pos, id_size)
        _total_io, pos = _read_int(data, pos, cnt_size)

        io_map: Dict[int, bytes] = {}
        for val_size in (1, 2, 4, 8):
            n_io, pos = _read_int(data, pos, cnt_size)
            for _j in range(n_io):
                io_id, pos = _read_int(data, pos, id_size)
                io_map[io_id] = data[pos : pos + val_size]
                pos += val_size

        if is_ext:
            nx, pos = _read_int(data, pos, 2)
            for _j in range(nx):
                io_id, pos = _read_int(data, pos, 2)
                xlen, pos = _read_int(data, pos, 2)
                io_map[io_id] = data[pos : pos + xlen]
                pos += xlen

        lat = lat_i / 1e7
        lon = lon_i / 1e7
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
            continue

        ts_iso = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).isoformat()
        rec: Dict[str, Any] = {
            "timestamp": ts_iso,
            "latitude": round(lat, 6),
            "longitude": round(lon, 6),
            "altitude_m": float(alt_m),
            "course": float(angle_deg % 360),
            "speed_kn": round(speed_kmh * KNOTS_PER_KMH, 2),
            "satellites": int(sats),
        }
        _apply_io(io_map, rec)
        records.append(rec)

    if pos >= len(data):
        raise ValueError("Missing trailing record count")
    count2 = data[pos]
    if count1 != count2:
        raise ValueError(f"Record count mismatch: {count1} != {count2}")

    return protocol, records


async def handle_teltonika_session(
    first2: bytes,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    post_cb: Callable[[str, str, List[Dict[str, Any]]], Awaitable[dict]],
    idle_timeout: float = 30.0,
) -> None:
    peer = writer.get_extra_info("peername")
    imei_len = struct.unpack(">H", first2)[0]
    if imei_len != 15:
        writer.write(b"\x00")
        await writer.drain()
        return
    imei_bytes = await asyncio.wait_for(reader.readexactly(imei_len), timeout=idle_timeout)
    imei = imei_bytes.decode("ascii", errors="strict")
    if not is_valid_imei(imei):
        writer.write(b"\x00")
        await writer.drain()
        return
    writer.write(b"\x01")
    await writer.drain()
    log.info("Accepted handshake from IMEI %s (%s)", imei, peer)

    while True:
        try:
            hdr = await asyncio.wait_for(reader.readexactly(8), timeout=idle_timeout)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            break
        preamble, data_len = struct.unpack(">II", hdr)
        if preamble != 0 or data_len < 3 or data_len + 12 > MAX_PACKET_BYTES:
            log.warning("Invalid frame header from %s", imei)
            break
        rest = await asyncio.wait_for(reader.readexactly(data_len + 4), timeout=idle_timeout)
        try:
            protocol, records = decode_avl_packet(hdr + rest)
        except ValueError as exc:
            log.warning("Decode failed for %s: %s", imei, exc)
            break

        if records:
            res = await post_cb(imei, protocol, records)
            log.info("Forwarded %d records for %s (%s) -> %s", len(records), imei, protocol, res.get("status"))
        writer.write(struct.pack(">I", len(records)))
        await writer.drain()
