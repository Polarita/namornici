"""Unit tests for Teltonika Codec 8 & Codec 8 Extended decoder."""
import struct
from codec8 import crc16_ibm, decode_avl_packet, is_valid_imei


def build_frame(codec_id: int, lat: float, lon: float, speed_kmh: int, ignition: int, ext_mv: int, temp_c: float) -> bytes:
    is_ext = codec_id == 0x8E
    ts_ms = 1784109600000  # 2026-07-15T10:00:00Z
    avl = struct.pack(">QBiiHHBH", ts_ms, 0, int(lon * 1e7), int(lat * 1e7), 5, 180, 12, speed_kmh)
    if is_ext:
        io = struct.pack(">HH", 239, 3)            # event_io=239, total_io=3
        io += struct.pack(">HHB", 1, 239, ignition)  # n1=1: 239=ignition
        io += struct.pack(">HHHh h".replace(" ", ""), 2, 66, ext_mv, 25, int(temp_c * 100))  # n2=2: 66, 25
        io += struct.pack(">HHH", 0, 0, 0)         # n4=0, n8=0, nx=0
    else:
        io = struct.pack(">BB", 239, 3)            # event_io=239, total_io=3
        io += struct.pack(">BBB", 1, 239, ignition)  # n1=1: 239=ignition
        io += struct.pack(">BBHBh", 2, 66, ext_mv, 25, int(temp_c * 100))  # n2=2: 66, 25
        io += struct.pack(">BB", 0, 0)             # n4=0, n8=0
    data = bytes([codec_id, 1]) + avl + io + bytes([1])
    crc = crc16_ibm(data)
    return struct.pack(">II", 0, len(data)) + data + struct.pack(">I", crc)


def run_all():
    assert is_valid_imei("359632101234567")
    assert not is_valid_imei("12345")
    assert not is_valid_imei("35963210123456A")

    for cid, expected_proto in ((0x08, "codec8"), (0x8E, "codec8e")):
        frame = build_frame(cid, 38.829512, 20.713410, 11, 1, 12850, 23.45)
        proto, recs = decode_avl_packet(frame)
        assert proto == expected_proto
        assert len(recs) == 1
        r = recs[0]
        assert abs(r["latitude"] - 38.829512) < 1e-5
        assert abs(r["longitude"] - 20.713410) < 1e-5
        assert r["ignition_on"] is True
        assert r["battery_v"] == 12.85
        assert r["ble_temp_c"] == 23.45

    bad = bytearray(build_frame(0x8E, 43.5, 16.4, 5, 0, 12500, 18.0))
    bad[-1] ^= 0xFF
    try:
        decode_avl_packet(bytes(bad))
        raise AssertionError("Expected CRC failure")
    except ValueError:
        pass

    print("CODEC8 & CODEC8E TESTS PASSED 100%!")


if __name__ == "__main__":
    run_all()
