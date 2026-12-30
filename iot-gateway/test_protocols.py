"""Unit tests for Teltonika Codec 8/8E, H02 (ASCII + binary), and GT06 decoders."""
import struct
from protocols.gt06 import build_gt06_ack, crc16_itu, parse_gt06_frame
from protocols.h02 import decode_h02_ascii, decode_h02_binary
from protocols.teltonika import crc16_ibm, decode_avl_packet


def _build_teltonika(codec_id: int, lat: float, lon: float, speed_kmh: int, ign: int, ext_mv: int, temp_c: float) -> bytes:
    ts_ms = 1784109600000
    avl = struct.pack(">QBiiHHBH", ts_ms, 0, int(lon * 1e7), int(lat * 1e7), 5, 180, 12, speed_kmh)
    if codec_id == 0x8E:
        io = struct.pack(">HH", 239, 3)
        io += struct.pack(">HHB", 1, 239, ign)
        io += struct.pack(">HHHh" + "h", 2, 66, ext_mv, 25, int(temp_c * 100))
        io += struct.pack(">HHH", 0, 0, 0)
    else:
        io = struct.pack(">BB", 239, 3)
        io += struct.pack(">BBB", 1, 239, ign)
        io += struct.pack(">BBHBh", 2, 66, ext_mv, 25, int(temp_c * 100))
        io += struct.pack(">BB", 0, 0)
    data = bytes([codec_id, 1]) + avl + io + bytes([1])
    return struct.pack(">II", 0, len(data)) + data + struct.pack(">I", crc16_ibm(data))


def _build_gt06_frame(proto: int, payload: bytes, serial: int = 1) -> bytes:
    length = 1 + len(payload) + 2 + 2
    body = bytes([length, proto]) + payload + struct.pack(">H", serial)
    return b"\x78\x78" + body + struct.pack(">H", crc16_itu(body)) + b"\x0d\x0a"


def test_teltonika():
    for cid, expected in ((0x08, "codec8"), (0x8E, "codec8e")):
        p, recs = decode_avl_packet(_build_teltonika(cid, 38.829512, 20.713410, 11, 1, 12850, 23.45))
        assert p == expected and len(recs) == 1
        assert abs(recs[0]["latitude"] - 38.829512) < 1e-5
        assert recs[0]["ignition_on"] is True
        assert recs[0]["battery_v"] == 12.85


def test_h02_ascii():
    dev_id, recs, ack = decode_h02_ascii("*HQ,9171234567,V1,100512,A,3849.7707,N,02042.8046,E,6.50,180,150726,FBFFFBFF#")
    assert dev_id == "9171234567" and len(recs) == 1
    assert abs(recs[0]["latitude"] - 38.829512) < 1e-4
    assert abs(recs[0]["longitude"] - 20.713410) < 1e-4
    assert recs[0]["speed_kn"] == 6.5
    assert recs[0]["ignition_on"] is True
    assert ack == b"*HQ,9171234567,V4,V1,100512#"

    # Invalid GPS fix 'V'
    dev_id, recs, ack = decode_h02_ascii("*HQ,9171234567,V1,100512,V,3849.7707,S,02042.8046,W,0,0,150726,FFFFFFFF#")
    assert dev_id == "9171234567" and recs == [] and ack is not None

    # Heartbeat
    dev_id, recs, ack = decode_h02_ascii("*HQ,9171234567,HTBT#")
    assert dev_id == "9171234567" and recs == [] and ack == b"*HQ,9171234567,HTBT#"

    # Southern/Western hemisphere
    dev_id, recs, _ = decode_h02_ascii("*HQ,9171234567,V1,100512,A,3352.0000,S,07040.0000,W,3.20,90,150726,FFFFFFFF#")
    assert recs[0]["latitude"] < -33.8 and recs[0]["longitude"] < -70.6
    assert recs[0]["ignition_on"] is False


def test_h02_binary():
    # ID 9171234567, 10:05:12 15/07/26, 38°49.7707'N, 020°42.8046'E, flags=0x0E (E+N+valid)
    frame = bytes.fromhex(
        "24"
        "9171234567"
        "100512"
        "150726"
        "38497707"
        "00"
        "02042804"
        "6E"
        "0065"
        "18"
        "FBFFFBFF"
        "000000"
    )
    assert len(frame) == 32
    dev_id, recs = decode_h02_binary(frame)
    assert dev_id == "9171234567" and len(recs) == 1
    assert abs(recs[0]["latitude"] - 38.829512) < 1e-4
    assert abs(recs[0]["longitude"] - 20.713410) < 1e-4
    assert recs[0]["speed_kn"] == 6.5
    assert recs[0]["ignition_on"] is True


def test_gt06():
    # Standard GT06 ACK CRC-ITU-T reference vector: 05 01 00 01 -> 0xD9DC
    assert crc16_itu(bytes.fromhex("05010001")) == 0xD9DC
    assert build_gt06_ack(0x01, 1) == bytes.fromhex("787805010001D9DC0D0A")

    # Login 0x01: IMEI 359632101234567
    login_frame = _build_gt06_frame(0x01, bytes.fromhex("0359632101234567"), serial=1)
    p = parse_gt06_frame(login_frame)
    assert p["type"] == "login" and p["imei"] == "359632101234567"
    assert p["ack"] == bytes.fromhex("787805010001D9DC0D0A")

    # Location 0x12 (38.829512 N, 20.713410 E)
    lat_i = int(38.829512 * 1800000)
    lon_i = int(20.713410 * 1800000)
    course_status = 0x1000 | 0x0400 | 180  # valid + north + east + 180 deg
    loc_payload = struct.pack(">BBBBBBBIIBH", 26, 7, 15, 10, 5, 12, 0xCA, lat_i, lon_i, 11, course_status)
    p12 = parse_gt06_frame(_build_gt06_frame(0x12, loc_payload, serial=2))
    assert p12["type"] == "location" and len(p12["records"]) == 1
    assert abs(p12["records"][0]["latitude"] - 38.829512) < 1e-5
    assert p12["records"][0]["satellites"] == 10

    # 4G Location 0x22 with ACC byte = 1
    loc22_payload = loc_payload + bytes(8) + bytes([1])
    p22 = parse_gt06_frame(_build_gt06_frame(0x22, loc22_payload, serial=3))
    assert p22["records"][0]["ignition_on"] is True

    # Heartbeat 0x13: ACC on (0x02), voltage level 5 (4.1V), gsm 4
    hb = parse_gt06_frame(_build_gt06_frame(0x13, bytes([0x02, 5, 4, 0, 0]), serial=4))
    assert hb["type"] == "heartbeat"
    assert hb["status"]["ignition_on"] is True
    assert hb["status"]["backup_battery_v"] == 4.1
    assert hb["status"]["gsm_signal"] == 4
    assert hb["ack"] is not None

    # Bad CRC rejected
    bad = bytearray(login_frame)
    bad[-3] ^= 0xFF
    try:
        parse_gt06_frame(bytes(bad))
        raise AssertionError("Expected CRC failure")
    except ValueError:
        pass


if __name__ == "__main__":
    test_teltonika()
    test_h02_ascii()
    test_h02_binary()
    test_gt06()
    print("ALL IOT PROTOCOL TESTS PASSED (Teltonika Codec 8/8E, H02 ASCII/Binary, GT06)!")
